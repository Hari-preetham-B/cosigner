"""Tests for durable non-payment effect storage and state machine."""

import pytest

from cosigner.effects.non_payment_effect_ledger import (
    IdempotencyConflictError,
    NonPaymentEffectError,
    NonPaymentEffectState,
    NonPaymentEffectTransitionError,
    NonPaymentEffectType,
    claim_for_dispatch,
    create_non_payment_effect,
    get_non_payment_effect,
    list_non_payment_effects,
    transition_non_payment_effect,
)
from cosigner.storage.audit import verify_audit_chain


def test_create_and_retrieve_non_payment_effect(tmp_path):
    db_path = tmp_path / "cosigner.db"

    effect = create_non_payment_effect(
        db_path,
        effect_type=NonPaymentEffectType.CALENDAR_REMINDER_CREATE,
        source_id="source-001.eml",
        content_sha256="a" * 64,
        idempotency_key="cal-test-key-1",
        payload={"title": "Electric Bill Due", "start_utc": "2026-12-01T10:00:00Z"},
        authorization_id="auth-policy-01",
    )

    assert effect.state == NonPaymentEffectState.PENDING
    assert effect.idempotency_key == "cal-test-key-1"
    assert effect.authorization_id == "auth-policy-01"

    retrieved = get_non_payment_effect(db_path, effect.effect_id)
    assert retrieved is not None
    assert retrieved.effect_id == effect.effect_id
    assert retrieved.payload["title"] == "Electric Bill Due"

    audit_res = verify_audit_chain(db_path)
    assert audit_res["valid"] is True
    assert audit_res["event_count"] == 1


def test_idempotent_duplicate_returns_existing(tmp_path):
    db_path = tmp_path / "cosigner.db"

    effect1 = create_non_payment_effect(
        db_path,
        effect_type=NonPaymentEffectType.DIGEST_WRITE,
        source_id="digest-001",
        content_sha256="b" * 64,
        idempotency_key="digest-key-1",
        payload={"run_id": "run-001", "digest_id": "dig-1"},
    )

    effect2 = create_non_payment_effect(
        db_path,
        effect_type=NonPaymentEffectType.DIGEST_WRITE,
        source_id="digest-001",
        content_sha256="b" * 64,
        idempotency_key="digest-key-1",
        payload={"run_id": "run-001", "digest_id": "dig-1"},
    )

    assert effect1.effect_id == effect2.effect_id


def test_idempotency_conflict_raises_error(tmp_path):
    db_path = tmp_path / "cosigner.db"

    create_non_payment_effect(
        db_path,
        effect_type=NonPaymentEffectType.DIGEST_WRITE,
        source_id="digest-001",
        content_sha256="b" * 64,
        idempotency_key="digest-key-1",
        payload={"run_id": "run-001", "digest_id": "dig-1"},
    )

    with pytest.raises(IdempotencyConflictError):
        create_non_payment_effect(
            db_path,
            effect_type=NonPaymentEffectType.DIGEST_WRITE,
            source_id="digest-001",
            content_sha256="b" * 64,
            idempotency_key="digest-key-1",
            payload={"run_id": "run-001", "digest_id": "dig-CONFLICT"},
        )


def test_effect_state_transitions(tmp_path):
    db_path = tmp_path / "cosigner.db"

    effect = create_non_payment_effect(
        db_path,
        effect_type=NonPaymentEffectType.CALENDAR_REMINDER_CREATE,
        source_id="source-001.eml",
        content_sha256="c" * 64,
        idempotency_key="cal-key-transitions",
        payload={"title": "Reminder"},
    )

    # Claim for dispatch
    claimed = claim_for_dispatch(db_path, effect.effect_id, attempt_id="att-1")
    assert claimed.state == NonPaymentEffectState.DISPATCHING
    assert claimed.attempt_count == 1
    assert claimed.attempt_id == "att-1"

    # Invalid transition (e.g. DISPATCHING -> PENDING directly is not allowed)
    with pytest.raises(NonPaymentEffectTransitionError):
        transition_non_payment_effect(
            db_path,
            effect.effect_id,
            expected_state=NonPaymentEffectState.DISPATCHING,
            new_state=NonPaymentEffectState.PENDING,
        )

    # DISPATCHING -> UNCERTAIN
    uncertain = transition_non_payment_effect(
        db_path,
        effect.effect_id,
        expected_state=NonPaymentEffectState.DISPATCHING,
        new_state=NonPaymentEffectState.UNCERTAIN,
        error={"reason": "Timeout before confirmation"},
    )
    assert uncertain.state == NonPaymentEffectState.UNCERTAIN

    # UNCERTAIN -> SUCCEEDED upon reconciliation
    succeeded = transition_non_payment_effect(
        db_path,
        effect.effect_id,
        expected_state=NonPaymentEffectState.UNCERTAIN,
        new_state=NonPaymentEffectState.SUCCEEDED,
        result={"written": True},
    )
    assert succeeded.state == NonPaymentEffectState.SUCCEEDED

    # SUCCEEDED is terminal
    with pytest.raises(NonPaymentEffectTransitionError):
        transition_non_payment_effect(
            db_path,
            effect.effect_id,
            expected_state=NonPaymentEffectState.SUCCEEDED,
            new_state=NonPaymentEffectState.PENDING,
        )

    audit_res = verify_audit_chain(db_path)
    assert audit_res["valid"] is True
    assert audit_res["event_count"] == 4  # CREATED + DISPATCHING + UNCERTAIN + SUCCEEDED
