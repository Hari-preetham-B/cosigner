"""Transactional SQLite ledger for non-payment external effects."""

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from cosigner.models import (
    NonPaymentEffect,
    NonPaymentEffectState,
    NonPaymentEffectType,
)
from cosigner.storage.audit import append_event
from cosigner.storage.database import get_connection, initialize_database


class NonPaymentEffectError(RuntimeError):
    """An operation on a non-payment effect failed."""


class NonPaymentEffectTransitionError(NonPaymentEffectError):
    """An effect state transition is invalid or stale."""


class IdempotencyConflictError(NonPaymentEffectError):
    """Idempotency key was reused with a different payload hash."""


_ALLOWED_TRANSITIONS: dict[NonPaymentEffectState, set[NonPaymentEffectState]] = {
    NonPaymentEffectState.PENDING: {
        NonPaymentEffectState.DISPATCHING,
    },
    NonPaymentEffectState.DISPATCHING: {
        NonPaymentEffectState.SUCCEEDED,
        NonPaymentEffectState.FAILED,
        NonPaymentEffectState.UNCERTAIN,
    },
    NonPaymentEffectState.UNCERTAIN: {
        NonPaymentEffectState.SUCCEEDED,
        NonPaymentEffectState.FAILED,
        NonPaymentEffectState.PENDING,
    },
    NonPaymentEffectState.SUCCEEDED: set(),
    NonPaymentEffectState.FAILED: set(),
}


def _canonical_payload(payload: dict[str, Any]) -> tuple[str, str]:
    canonical = json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    payload_hash = hashlib.sha256(canonical.encode("utf-8")).hexdigest()
    return canonical, payload_hash


def _row_to_model(row: sqlite3.Row) -> NonPaymentEffect:
    return NonPaymentEffect(
        effect_id=row["effect_id"],
        effect_type=NonPaymentEffectType(row["effect_type"]),
        source_id=row["source_id"],
        content_sha256=row["content_sha256"],
        idempotency_key=row["idempotency_key"],
        payload=json.loads(row["payload_json"]),
        payload_hash=row["payload_hash"],
        state=NonPaymentEffectState(row["state"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
        result=json.loads(row["result_json"]) if row["result_json"] else None,
        error=json.loads(row["error_json"]) if row["error_json"] else None,
        attempt_count=row["attempt_count"],
        attempt_id=row["attempt_id"],
        dispatch_started_at=row["dispatch_started_at"],
        authorization_id=row["authorization_id"],
    )


def create_non_payment_effect(
    db_path: str | Path,
    *,
    effect_type: NonPaymentEffectType | str,
    source_id: str,
    content_sha256: str,
    idempotency_key: str,
    payload: dict[str, Any],
    authorization_id: str | None = None,
) -> NonPaymentEffect:
    """Create a persistent non-payment effect with idempotency enforcement.

    Reusing the same idempotency_key with identical payload_hash returns the existing effect.
    Reusing with a different payload_hash raises IdempotencyConflictError.
    """

    if isinstance(effect_type, str):
        try:
            effect_type = NonPaymentEffectType(effect_type)
        except ValueError as exc:
            raise NonPaymentEffectError(f"Unsupported non-payment effect type: {effect_type}") from exc

    if not source_id.strip():
        raise ValueError("source_id cannot be blank.")
    if len(content_sha256) != 64:
        raise ValueError("content_sha256 must be a 64-character hex string.")
    if not idempotency_key.strip():
        raise ValueError("idempotency_key cannot be blank.")

    canonical_payload_json, payload_hash = _canonical_payload(payload)
    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        existing = connection.execute(
            "SELECT * FROM non_payment_effects WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()

        if existing is not None:
            if existing["payload_hash"] != payload_hash:
                raise IdempotencyConflictError(
                    f"Idempotency key '{idempotency_key}' was previously used with a different payload hash."
                )
            return _row_to_model(existing)

        effect_id = f"NPE-{uuid.uuid4().hex}"
        now = datetime.now(timezone.utc).isoformat()

        connection.execute(
            """
            INSERT INTO non_payment_effects (
                effect_id, effect_type, source_id, content_sha256,
                idempotency_key, payload_json, payload_hash, state,
                attempt_count, attempt_id, dispatch_started_at,
                authorization_id, result_json, error_json,
                created_at, updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, NULL, ?, NULL, NULL, ?, ?)
            """,
            (
                effect_id,
                effect_type.value,
                source_id,
                content_sha256,
                idempotency_key,
                canonical_payload_json,
                payload_hash,
                NonPaymentEffectState.PENDING.value,
                authorization_id,
                now,
                now,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="non_payment_effect",
            entity_id=effect_id,
            event_type="NON_PAYMENT_EFFECT_CREATED",
            new_state=NonPaymentEffectState.PENDING.value,
            payload={
                "effect_type": effect_type.value,
                "source_id": source_id,
                "content_sha256": content_sha256,
                "idempotency_key": idempotency_key,
                "authorization_id": authorization_id,
            },
        )

        row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()
        return _row_to_model(row)


def get_non_payment_effect(db_path: str | Path, effect_id: str) -> NonPaymentEffect | None:
    """Retrieve an effect by its effect_id."""
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()
        return _row_to_model(row) if row else None


def get_non_payment_effect_by_idempotency_key(
    db_path: str | Path, idempotency_key: str
) -> NonPaymentEffect | None:
    """Retrieve an effect by its idempotency key."""
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE idempotency_key = ?",
            (idempotency_key,),
        ).fetchone()
        return _row_to_model(row) if row else None


def list_non_payment_effects(
    db_path: str | Path,
    *,
    state: NonPaymentEffectState | None = None,
    effect_type: NonPaymentEffectType | None = None,
) -> list[NonPaymentEffect]:
    """List non-payment effects filtered by state and/or type."""
    initialize_database(db_path)
    with get_connection(db_path) as connection:
        query = "SELECT * FROM non_payment_effects WHERE 1=1"
        params: list[Any] = []
        if state is not None:
            query += " AND state = ?"
            params.append(state.value)
        if effect_type is not None:
            query += " AND effect_type = ?"
            params.append(effect_type.value)
        query += " ORDER BY created_at ASC"
        rows = connection.execute(query, params).fetchall()
        return [_row_to_model(r) for r in rows]


def claim_for_dispatch(
    db_path: str | Path,
    effect_id: str,
    attempt_id: str,
) -> NonPaymentEffect:
    """Atomically claim a PENDING effect for dispatch, recording attempt details before network/write."""
    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()

        if row is None:
            raise NonPaymentEffectError(f"Effect '{effect_id}' does not exist.")

        current_state = NonPaymentEffectState(row["state"])
        if current_state != NonPaymentEffectState.PENDING:
            raise NonPaymentEffectTransitionError(
                f"Cannot claim effect '{effect_id}' in state '{current_state.value}'; expected PENDING."
            )

        now = datetime.now(timezone.utc).isoformat()
        new_attempt_count = row["attempt_count"] + 1

        connection.execute(
            """
            UPDATE non_payment_effects
            SET state = ?,
                attempt_id = ?,
                attempt_count = ?,
                dispatch_started_at = ?,
                updated_at = ?
            WHERE effect_id = ? AND state = ?
            """,
            (
                NonPaymentEffectState.DISPATCHING.value,
                attempt_id,
                new_attempt_count,
                now,
                now,
                effect_id,
                NonPaymentEffectState.PENDING.value,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="non_payment_effect",
            entity_id=effect_id,
            event_type="NON_PAYMENT_EFFECT_DISPATCHING",
            previous_state=current_state.value,
            new_state=NonPaymentEffectState.DISPATCHING.value,
            payload={
                "attempt_id": attempt_id,
                "attempt_count": new_attempt_count,
                "dispatch_started_at": now,
            },
        )

        updated_row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()
        return _row_to_model(updated_row)


def transition_non_payment_effect(
    db_path: str | Path,
    effect_id: str,
    *,
    expected_state: NonPaymentEffectState,
    new_state: NonPaymentEffectState,
    result: dict[str, Any] | None = None,
    error: dict[str, Any] | None = None,
) -> NonPaymentEffect:
    """Transition an effect to a new state using atomic compare-and-set semantics."""
    allowed = _ALLOWED_TRANSITIONS.get(expected_state, set())
    if new_state not in allowed:
        raise NonPaymentEffectTransitionError(
            f"Invalid transition from '{expected_state.value}' to '{new_state.value}'."
        )

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()

        if row is None:
            raise NonPaymentEffectError(f"Effect '{effect_id}' does not exist.")

        actual_state = NonPaymentEffectState(row["state"])
        if actual_state != expected_state:
            raise NonPaymentEffectTransitionError(
                f"Effect '{effect_id}' state is '{actual_state.value}', expected '{expected_state.value}'."
            )

        now = datetime.now(timezone.utc).isoformat()
        result_json = json.dumps(result, sort_keys=True, separators=(",", ":")) if result else None
        error_json = json.dumps(error, sort_keys=True, separators=(",", ":")) if error else None

        connection.execute(
            """
            UPDATE non_payment_effects
            SET state = ?,
                result_json = COALESCE(?, result_json),
                error_json = COALESCE(?, error_json),
                updated_at = ?
            WHERE effect_id = ? AND state = ?
            """,
            (
                new_state.value,
                result_json,
                error_json,
                now,
                effect_id,
                expected_state.value,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="non_payment_effect",
            entity_id=effect_id,
            event_type=f"NON_PAYMENT_EFFECT_{new_state.value}",
            previous_state=expected_state.value,
            new_state=new_state.value,
            payload={
                "attempt_id": row["attempt_id"],
                "has_result": result is not None,
                "has_error": error is not None,
            },
        )

        updated_row = connection.execute(
            "SELECT * FROM non_payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()
        return _row_to_model(updated_row)
