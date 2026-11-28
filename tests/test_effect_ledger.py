"""Tests for the durable payment effect ledger."""

import sqlite3

import pytest

from cosigner.effects.effect_ledger import (
    EffectState,
    EffectTransitionError,
    create_effect,
    get_effect,
    list_effects,
    transition_effect,
)


def make_effect(db_path, **overrides):
    values = {
        "item_id": "ITEM-001",
        "payee_id": "PAYEE-001",
        "payee_version": 1,
        "amount_minor": 125050,
        "currency": "INR",
        "reference": "INV-001",
        "idempotency_key": "effect-idempotency-001",
    }
    values.update(overrides)
    return create_effect(db_path, **values)


def test_create_effect_starts_in_intent(tmp_path):
    db_path = tmp_path / "cosigner.db"

    effect = make_effect(db_path)

    assert effect["effect_id"].startswith("EFF-")
    assert effect["state"] == EffectState.INTENT.value
    assert effect["item_id"] == "ITEM-001"
    assert effect["payee_id"] == "PAYEE-001"
    assert effect["payee_version"] == 1
    assert effect["amount_minor"] == 125050
    assert effect["currency"] == "INR"
    assert effect["provider_payment_id"] is None
    assert effect["error_code"] is None


def test_intent_can_transition_to_sending(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    updated = transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    assert updated["state"] == EffectState.SENDING.value


def test_sending_can_transition_to_success(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    updated = transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.SENDING,
        new_state=EffectState.SUCCEEDED,
        provider_payment_id="SIM-123456",
    )

    assert updated["state"] == EffectState.SUCCEEDED.value
    assert updated["provider_payment_id"] == "SIM-123456"


def test_success_requires_provider_payment_id(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    with pytest.raises(ValueError, match="provider payment ID"):
        transition_effect(
            db_path,
            effect["effect_id"],
            expected_state=EffectState.SENDING,
            new_state=EffectState.SUCCEEDED,
        )


def test_sending_can_transition_to_unknown(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    updated = transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.SENDING,
        new_state=EffectState.UNKNOWN,
        error_code="TRANSPORT_ERROR",
    )

    assert updated["state"] == EffectState.UNKNOWN.value
    assert updated["error_code"] == "TRANSPORT_ERROR"


def test_unknown_cannot_transition_directly_to_sending(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )
    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.SENDING,
        new_state=EffectState.UNKNOWN,
        error_code="TIMEOUT",
    )

    with pytest.raises(EffectTransitionError, match="not allowed"):
        transition_effect(
            db_path,
            effect["effect_id"],
            expected_state=EffectState.UNKNOWN,
            new_state=EffectState.SENDING,
        )


def test_unknown_can_be_resolved_by_reconciliation(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )
    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.SENDING,
        new_state=EffectState.UNKNOWN,
        error_code="TIMEOUT",
    )

    updated = transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.UNKNOWN,
        new_state=EffectState.SUCCEEDED,
        provider_payment_id="SIM-RECONCILED",
    )

    assert updated["state"] == EffectState.SUCCEEDED.value
    assert updated["provider_payment_id"] == "SIM-RECONCILED"


def test_intent_can_be_cancelled_before_submission(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    updated = transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.CANCELLED,
    )

    assert updated["state"] == EffectState.CANCELLED.value


def test_stale_expected_state_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    with pytest.raises(EffectTransitionError, match="state changed"):
        transition_effect(
            db_path,
            effect["effect_id"],
            expected_state=EffectState.INTENT,
            new_state=EffectState.CANCELLED,
        )


def test_duplicate_idempotency_key_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    make_effect(db_path)

    with pytest.raises(sqlite3.IntegrityError):
        make_effect(
            db_path,
            item_id="ITEM-002",
            idempotency_key="effect-idempotency-001",
        )


def test_invalid_amount_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="positive integer"):
        make_effect(
            tmp_path / "cosigner.db",
            amount_minor=0,
        )


def test_invalid_payee_version_is_rejected(tmp_path):
    with pytest.raises(ValueError, match="positive integer"):
        make_effect(
            tmp_path / "cosigner.db",
            payee_version=0,
        )


def test_effect_listing_can_filter_by_item(tmp_path):
    db_path = tmp_path / "cosigner.db"
    first = make_effect(db_path)
    second = make_effect(
        db_path,
        item_id="ITEM-002",
        idempotency_key="effect-idempotency-002",
    )

    assert len(list_effects(db_path)) == 2
    filtered = list_effects(db_path, item_id="ITEM-001")
    assert len(filtered) == 1
    assert filtered[0]["effect_id"] == first["effect_id"]
    assert get_effect(db_path, second["effect_id"]) is not None


def test_missing_effect_returns_none(tmp_path):
    assert get_effect(
        tmp_path / "cosigner.db",
        "EFF-DOES-NOT-EXIST",
    ) is None



def test_effect_creation_and_transitions_are_audited(tmp_path):
    from cosigner.storage.audit import verify_audit_chain

    db_path = tmp_path / "audited-effects.db"
    effect = make_effect(db_path)

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.INTENT,
        new_state=EffectState.SENDING,
    )

    transition_effect(
        db_path,
        effect["effect_id"],
        expected_state=EffectState.SENDING,
        new_state=EffectState.SUCCEEDED,
        provider_payment_id="SIM-AUDITED-001",
    )

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 3

    with sqlite3.connect(db_path) as connection:
        events = connection.execute(
            """
            SELECT event_type, previous_state, new_state
            FROM audit_events
            ORDER BY sequence
            """
        ).fetchall()

    assert events == [
        ("EFFECT_CREATED", None, "INTENT"),
        ("EFFECT_STATE_CHANGED", "INTENT", "SENDING"),
        ("EFFECT_STATE_CHANGED", "SENDING", "SUCCEEDED"),
    ]


def test_effect_creation_rolls_back_when_audit_fails(tmp_path, monkeypatch):
    import cosigner.effects.effect_ledger as ledger_module

    db_path = tmp_path / "effect-create-audit-failure.db"

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(ledger_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        make_effect(db_path)

    with sqlite3.connect(db_path) as connection:
        count = connection.execute(
            "SELECT COUNT(*) FROM payment_effects"
        ).fetchone()[0]

    assert count == 0


def test_effect_transition_rolls_back_when_audit_fails(tmp_path, monkeypatch):
    import cosigner.effects.effect_ledger as ledger_module

    db_path = tmp_path / "effect-transition-audit-failure.db"
    effect = make_effect(db_path)

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(ledger_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        transition_effect(
            db_path,
            effect["effect_id"],
            expected_state=EffectState.INTENT,
            new_state=EffectState.SENDING,
        )

    stored = get_effect(db_path, effect["effect_id"])
    assert stored is not None
    assert stored["state"] == EffectState.INTENT.value
