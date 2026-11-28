"""Tests for one-time payment-bound approvals."""

import hashlib
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from cosigner.approvals.approval_store import (
    ApprovalError,
    consume_approval_token,
    consume_approval_and_mark_sending,
    issue_approval_token,
)
from cosigner.effects.effect_ledger import (
    EffectState,
    create_effect,
    transition_effect,
)
from cosigner.storage.database import (
    get_connection,
    initialize_database,
)


def make_effect(db_path, **overrides):
    # Approval dispatch requires the complete database schema,
    # including the persistent kill-switch singleton.
    initialize_database(db_path)

    values = {
        "item_id": "ITEM-001",
        "payee_id": "PAYEE-001",
        "payee_version": 1,
        "amount_minor": 125050,
        "currency": "INR",
        "reference": "INV-001",
        "idempotency_key": "approval-idempotency-001",
    }
    values.update(overrides)
    return create_effect(db_path, **values)


def test_issue_and_consume_approval(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    issued = issue_approval_token(db_path, effect["effect_id"])

    assert issued["token"]
    assert issued["effect_id"] == effect["effect_id"]

    consumed = consume_approval_token(
        db_path,
        effect["effect_id"],
        issued["token"],
    )

    assert consumed["effect_id"] == effect["effect_id"]
    assert consumed["request_hash"] == effect["request_hash"]


def test_plaintext_token_is_not_stored(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    with get_connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT token_hash
            FROM payment_approvals
            WHERE effect_id = ?
            """,
            (effect["effect_id"],),
        ).fetchone()

    assert row["token_hash"] == hashlib.sha256(
        issued["token"].encode("utf-8")
    ).hexdigest()
    assert row["token_hash"] != issued["token"]


def test_token_can_only_be_consumed_once(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    consume_approval_token(db_path, effect["effect_id"], issued["token"])

    with pytest.raises(ApprovalError, match="consumed"):
        consume_approval_token(db_path, effect["effect_id"], issued["token"])


def test_wrong_token_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issue_approval_token(db_path, effect["effect_id"])

    with pytest.raises(ApprovalError, match="invalid"):
        consume_approval_token(
            db_path,
            effect["effect_id"],
            "wrong-token-value",
        )


def test_expired_token_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued_at = datetime(2026, 11, 28, 10, 0, tzinfo=timezone.utc)

    issued = issue_approval_token(
        db_path,
        effect["effect_id"],
        ttl_seconds=60,
        now=issued_at,
    )

    with pytest.raises(ApprovalError, match="expired"):
        consume_approval_token(
            db_path,
            effect["effect_id"],
            issued["token"],
            now=issued_at + timedelta(seconds=60),
        )


def test_approval_cannot_be_issued_for_non_intent_effect(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.CANCELLED,
    )

    with pytest.raises(ApprovalError, match="INTENT"):
        issue_approval_token(db_path, effect["effect_id"])


def test_approval_cannot_be_consumed_after_effect_leaves_intent(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.CANCELLED,
    )

    with pytest.raises(ApprovalError, match="no longer awaiting"):
        consume_approval_token(
            db_path,
            effect["effect_id"],
            issued["token"],
        )


def test_only_one_approval_can_be_issued_per_effect(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    issue_approval_token(db_path, effect["effect_id"])

    with pytest.raises(ApprovalError, match="already been issued"):
        issue_approval_token(db_path, effect["effect_id"])


def test_unknown_effect_cannot_receive_approval(tmp_path):
    with pytest.raises(ApprovalError, match="does not exist"):
        issue_approval_token(
            tmp_path / "cosigner.db",
            "EFF-MISSING",
        )


def test_invalid_lifetime_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    with pytest.raises(ValueError, match="between 1 and 3600"):
        issue_approval_token(
            db_path,
            effect["effect_id"],
            ttl_seconds=0,
        )


def test_naive_timestamp_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    with pytest.raises(ValueError, match="timezone-aware"):
        issue_approval_token(
            db_path,
            effect["effect_id"],
            now=datetime(2026, 11, 28, 10, 0),
        )


def test_duplicate_approval_insert_is_atomic(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issue_approval_token(db_path, effect["effect_id"])

    with get_connection(db_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM payment_approvals"
        ).fetchone()[0]

    assert count == 1


def test_atomic_approval_consumption_marks_effect_sending(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    updated = consume_approval_and_mark_sending(
        db_path,
        effect["effect_id"],
        issued["token"],
    )

    assert updated["state"] == EffectState.SENDING.value

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is not None


def test_atomic_approval_failure_does_not_consume_token(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.CANCELLED,
    )

    with pytest.raises(ApprovalError, match="no longer awaiting"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is None


def test_atomic_approval_rejects_reuse(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    consume_approval_and_mark_sending(
        db_path,
        effect["effect_id"],
        issued["token"],
    )

    with pytest.raises(ApprovalError, match="consumed"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

def test_halted_kill_switch_blocks_atomic_approval_consumption(tmp_path):
    from cosigner.safety.kill_switch import halt

    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    halt(db_path, "Emergency stop")

    with pytest.raises(ApprovalError, match="kill switch is HALTED"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

        stored_effect = connection.execute(
            "SELECT state FROM payment_effects WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is None
    assert stored_effect["state"] == EffectState.INTENT.value




def test_missing_kill_switch_row_blocks_dispatch_without_consuming_approval(tmp_path):
    from cosigner.storage.database import get_connection

    db_path = tmp_path / "cosigner.db"
    from cosigner.storage.database import initialize_database

    initialize_database(db_path)
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM kill_switch WHERE singleton_id = 1")

    with pytest.raises(ApprovalError, match="kill switch is HALTED"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()
        persisted_effect = connection.execute(
            "SELECT state FROM payment_effects WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is None
    assert persisted_effect["state"] == "INTENT"



def test_missing_kill_switch_table_blocks_dispatch_without_consuming_approval(tmp_path):
    import sqlite3

    from cosigner.storage.database import initialize_database

    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    with sqlite3.connect(db_path) as connection:
        connection.execute("DROP TABLE kill_switch")

    with pytest.raises(ApprovalError, match="kill-switch state is unavailable"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()
        persisted_effect = connection.execute(
            "SELECT state FROM payment_effects WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is None
    assert persisted_effect["state"] == "INTENT"



def test_approval_lifecycle_is_audited(tmp_path):
    from cosigner.storage.audit import verify_audit_chain

    db_path = tmp_path / "audited-approvals.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 2

    consume_approval_and_mark_sending(
        db_path,
        effect["effect_id"],
        issued["token"],
    )

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 4

    with get_connection(db_path) as connection:
        events = connection.execute(
            """
            SELECT entity_type, event_type, previous_state, new_state
            FROM audit_events
            ORDER BY sequence
            """
        ).fetchall()

    assert [
        (row["entity_type"], row["event_type"], row["previous_state"], row["new_state"])
        for row in events
    ] == [
        ("payment_effect", "EFFECT_CREATED", None, "INTENT"),
        ("payment_approval", "APPROVAL_ISSUED", None, "ACTIVE"),
        ("payment_approval", "APPROVAL_CONSUMED", "ACTIVE", "CONSUMED"),
        ("payment_effect", "EFFECT_STATE_CHANGED", "INTENT", "SENDING"),
    ]


def test_approval_issuance_rolls_back_when_audit_fails(tmp_path, monkeypatch):
    import cosigner.approvals.approval_store as approval_module

    db_path = tmp_path / "approval-issue-audit-failure.db"
    effect = make_effect(db_path)

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(approval_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        issue_approval_token(db_path, effect["effect_id"])

    with get_connection(db_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM payment_approvals"
        ).fetchone()[0]

    assert count == 0


def test_atomic_approval_dispatch_rolls_back_when_audit_fails(
    tmp_path,
    monkeypatch,
):
    import cosigner.approvals.approval_store as approval_module

    db_path = tmp_path / "approval-dispatch-audit-failure.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(approval_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        consume_approval_and_mark_sending(
            db_path,
            effect["effect_id"],
            issued["token"],
        )

    with get_connection(db_path) as connection:
        approval = connection.execute(
            "SELECT consumed_at FROM payment_approvals WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()
        stored_effect = connection.execute(
            "SELECT state FROM payment_effects WHERE effect_id = ?",
            (effect["effect_id"],),
        ).fetchone()

    assert approval["consumed_at"] is None
    assert stored_effect["state"] == EffectState.INTENT.value


def test_standalone_approval_consumption_is_audited(tmp_path):
    from cosigner.storage.audit import verify_audit_chain

    db_path = tmp_path / "standalone-approval-audit.db"
    effect = make_effect(db_path)
    issued = issue_approval_token(db_path, effect["effect_id"])

    consume_approval_token(
        db_path,
        effect["effect_id"],
        issued["token"],
    )

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 3

    with get_connection(db_path) as connection:
        event = connection.execute(
            """
            SELECT event_type, previous_state, new_state
            FROM audit_events
            WHERE event_type = 'APPROVAL_CONSUMED'
            """
        ).fetchone()

    assert event is not None
    assert event["previous_state"] == "ACTIVE"
    assert event["new_state"] == "CONSUMED"
