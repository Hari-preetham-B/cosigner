"""Transactional SQLite ledger for payment effects."""

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from enum import StrEnum
from pathlib import Path

from cosigner.storage.database import get_connection
from cosigner.storage.audit import append_event


class EffectState(StrEnum):
    INTENT = "INTENT"
    SENDING = "SENDING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNKNOWN = "UNKNOWN"
    CANCELLED = "CANCELLED"


class EffectTransitionError(RuntimeError):
    """An effect state transition is invalid or stale."""


_ALLOWED_TRANSITIONS = {
    EffectState.INTENT: {
        EffectState.SENDING,
        EffectState.CANCELLED,
    },
    EffectState.SENDING: {
        EffectState.SUCCEEDED,
        EffectState.FAILED,
        EffectState.UNKNOWN,
    },
    EffectState.UNKNOWN: {
        EffectState.SUCCEEDED,
        EffectState.FAILED,
    },
    EffectState.SUCCEEDED: set(),
    EffectState.FAILED: set(),
    EffectState.CANCELLED: set(),
}


def initialize_effect_ledger(db_path: str | Path) -> None:
    """Create the durable payment effect table."""

    with get_connection(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_effects (
                effect_id TEXT PRIMARY KEY,
                item_id TEXT NOT NULL,
                payee_id TEXT NOT NULL,
                payee_version INTEGER NOT NULL CHECK (payee_version >= 1),
                amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                currency TEXT NOT NULL CHECK (length(currency) = 3),
                reference TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                request_hash TEXT NOT NULL,
                state TEXT NOT NULL CHECK (
                    state IN (
                        'INTENT', 'SENDING', 'SUCCEEDED',
                        'FAILED', 'UNKNOWN', 'CANCELLED'
                    )
                ),
                provider_payment_id TEXT,
                error_code TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_payment_effects_item
            ON payment_effects(item_id, created_at)
            """
        )


def create_effect(
    db_path: str | Path,
    *,
    item_id: str,
    payee_id: str,
    payee_version: int,
    amount_minor: int,
    currency: str,
    reference: str,
    idempotency_key: str,
) -> dict:
    """Create an immutable payment intent before any provider submission."""

    if not item_id.strip():
        raise ValueError("Item ID cannot be blank.")
    if not payee_id.strip():
        raise ValueError("Payee ID cannot be blank.")
    if type(payee_version) is not int or payee_version < 1:
        raise ValueError("Payee version must be a positive integer.")
    if type(amount_minor) is not int or amount_minor <= 0:
        raise ValueError("Payment amount must be a positive integer.")
    if len(currency) != 3 or not currency.isalpha() or currency != currency.upper():
        raise ValueError("Currency must be a three-letter uppercase code.")
    if not reference.strip():
        raise ValueError("Payment reference cannot be blank.")
    if (
        not isinstance(idempotency_key, str)
        or not 16 <= len(idempotency_key) <= 128
        or not idempotency_key.strip()
    ):
        raise ValueError("Idempotency key must contain 16 to 128 characters.")

    payload = {
        "item_id": item_id,
        "payee_id": payee_id,
        "payee_version": payee_version,
        "amount_minor": amount_minor,
        "currency": currency,
        "reference": reference,
    }
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"))
    request_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    effect_id = f"EFF-{uuid.uuid4().hex}"
    now = datetime.now(timezone.utc).isoformat()

    initialize_effect_ledger(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            """
            INSERT INTO payment_effects (
                effect_id, item_id, payee_id, payee_version,
                amount_minor, currency, reference, idempotency_key,
                request_hash, state, provider_payment_id, error_code,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)
            """,
            (
                effect_id,
                item_id,
                payee_id,
                payee_version,
                amount_minor,
                currency,
                reference,
                idempotency_key,
                request_hash,
                EffectState.INTENT.value,
                now,
                now,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="payment_effect",
            entity_id=effect_id,
            event_type="EFFECT_CREATED",
            new_state=EffectState.INTENT.value,
            payload={
                "item_id": item_id,
                "payee_id": payee_id,
                "payee_version": payee_version,
                "amount_minor": amount_minor,
                "currency": currency,
                "reference": reference,
                "request_hash": request_hash,
            },
        )

    result = get_effect(db_path, effect_id)
    if result is None:
        raise RuntimeError("Created payment effect could not be retrieved.")
    return result


def transition_effect(
    db_path: str | Path,
    effect_id: str,
    *,
    expected_state: EffectState,
    new_state: EffectState,
    provider_payment_id: str | None = None,
    error_code: str | None = None,
) -> dict:
    """Apply one permitted state transition using an atomic state comparison."""

    if new_state not in _ALLOWED_TRANSITIONS[expected_state]:
        raise EffectTransitionError(
            f"Transition {expected_state.value} -> {new_state.value} is not allowed."
        )

    if provider_payment_id is not None and not provider_payment_id.strip():
        raise ValueError("Provider payment ID cannot be blank.")

    if error_code is not None and not error_code.strip():
        raise ValueError("Error code cannot be blank.")

    if new_state == EffectState.SUCCEEDED and not provider_payment_id:
        raise ValueError("A successful effect requires a provider payment ID.")

    if new_state != EffectState.SUCCEEDED and provider_payment_id is not None:
        raise ValueError("Provider payment ID is only accepted for success.")

    if new_state not in {EffectState.FAILED, EffectState.UNKNOWN} and error_code is not None:
        raise ValueError("Error code is only accepted for failed or unknown effects.")

    now = datetime.now(timezone.utc).isoformat()
    initialize_effect_ledger(db_path)

    with get_connection(db_path) as connection:
        cursor = connection.execute(
            """
            UPDATE payment_effects
            SET state = ?,
                provider_payment_id = ?,
                error_code = ?,
                updated_at = ?
            WHERE effect_id = ?
              AND state = ?
            """,
            (
                new_state.value,
                provider_payment_id,
                error_code,
                now,
                effect_id,
                expected_state.value,
            ),
        )

        if cursor.rowcount != 1:
            raise EffectTransitionError(
                "Effect does not exist or its state changed. Reload before proceeding."
            )

        row = connection.execute(
            "SELECT * FROM payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()

        append_event(
            connection,
            db_path,
            entity_type="payment_effect",
            entity_id=effect_id,
            event_type="EFFECT_STATE_CHANGED",
            previous_state=expected_state.value,
            new_state=new_state.value,
            payload={
                "provider_payment_id": provider_payment_id,
                "error_code": error_code,
            },
        )

    return dict(row)


def get_effect(db_path: str | Path, effect_id: str) -> dict | None:
    """Retrieve one payment effect."""

    initialize_effect_ledger(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()

    return dict(row) if row is not None else None


def list_effects(
    db_path: str | Path,
    item_id: str | None = None,
) -> list[dict]:
    """List payment effects, optionally filtered by bill item."""

    initialize_effect_ledger(db_path)

    with get_connection(db_path) as connection:
        if item_id is None:
            rows = connection.execute(
                """
                SELECT * FROM payment_effects
                ORDER BY created_at, effect_id
                """
            ).fetchall()
        else:
            rows = connection.execute(
                """
                SELECT * FROM payment_effects
                WHERE item_id = ?
                ORDER BY created_at, effect_id
                """,
                (item_id,),
            ).fetchall()

    return [dict(row) for row in rows]
