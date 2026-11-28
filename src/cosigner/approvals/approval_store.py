"""Hash-only, expiring, one-time payment approval storage."""

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cosigner.effects.effect_ledger import (
    EffectState,
    initialize_effect_ledger,
)
from cosigner.storage.database import get_connection, initialize_database
from cosigner.storage.audit import append_event


class ApprovalError(RuntimeError):
    """An approval is invalid, expired, consumed, or no longer applicable."""


def _utc_now(value: datetime | None = None) -> datetime:
    result = value or datetime.now(timezone.utc)
    if result.tzinfo is None or result.utcoffset() is None:
        raise ValueError("Approval timestamps must be timezone-aware.")
    return result.astimezone(timezone.utc)


def _initialize_approvals(db_path: str | Path) -> None:
    initialize_effect_ledger(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS payment_approvals (
                approval_id TEXT PRIMARY KEY,
                effect_id TEXT NOT NULL UNIQUE,
                token_hash TEXT NOT NULL UNIQUE,
                request_hash TEXT NOT NULL,
                expires_at TEXT NOT NULL,
                consumed_at TEXT,
                created_at TEXT NOT NULL,
                FOREIGN KEY (effect_id)
                    REFERENCES payment_effects(effect_id)
            )
            """
        )


def issue_approval_token(
    db_path: str | Path,
    effect_id: str,
    *,
    ttl_seconds: int = 300,
    now: datetime | None = None,
) -> dict:
    """Issue a one-time token for one unchanged payment intent.

    Call this function only after an authorized human has explicitly
    approved the displayed payment details.
    """

    if type(ttl_seconds) is not int or not 1 <= ttl_seconds <= 3600:
        raise ValueError("Approval lifetime must be between 1 and 3600 seconds.")

    current = _utc_now(now)
    expires = current + timedelta(seconds=ttl_seconds)
    token = secrets.token_urlsafe(32)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    approval_id = f"APR-{secrets.token_hex(16)}"

    _initialize_approvals(db_path)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        effect = connection.execute(
            """
            SELECT effect_id, request_hash, state
            FROM payment_effects
            WHERE effect_id = ?
            """,
            (effect_id,),
        ).fetchone()

        if effect is None:
            raise ApprovalError("Payment effect does not exist.")

        if effect["state"] != EffectState.INTENT.value:
            raise ApprovalError("Only an unchanged INTENT can be approved.")

        try:
            connection.execute(
                """
                INSERT INTO payment_approvals (
                    approval_id, effect_id, token_hash, request_hash,
                    expires_at, consumed_at, created_at
                )
                VALUES (?, ?, ?, ?, ?, NULL, ?)
                """,
                (
                    approval_id,
                    effect_id,
                    token_hash,
                    effect["request_hash"],
                    expires.isoformat(),
                    current.isoformat(),
                ),
            )
        except sqlite3.IntegrityError as exc:
            raise ApprovalError(
                "An approval has already been issued for this payment effect."
            ) from exc

        append_event(
            connection,
            db_path,
            entity_type="payment_approval",
            entity_id=approval_id,
            event_type="APPROVAL_ISSUED",
            new_state="ACTIVE",
            payload={
                "effect_id": effect_id,
                "request_hash": effect["request_hash"],
                "expires_at": expires.isoformat(),
            },
        )

    # The plaintext token is returned only once and is never persisted.
    return {
        "approval_id": approval_id,
        "effect_id": effect_id,
        "token": token,
        "expires_at": expires.isoformat(),
    }


def consume_approval_token(
    db_path: str | Path,
    effect_id: str,
    token: str,
    *,
    now: datetime | None = None,
) -> dict:
    """Atomically consume a token and return its bound payment effect."""

    if not isinstance(token, str) or not token:
        raise ApprovalError("Approval token is invalid.")

    current = _utc_now(now)
    supplied_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    _initialize_approvals(db_path)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        approval = connection.execute(
            """
            SELECT approval_id, effect_id, token_hash, request_hash,
                   expires_at, consumed_at
            FROM payment_approvals
            WHERE effect_id = ?
            """,
            (effect_id,),
        ).fetchone()

        if approval is None:
            raise ApprovalError("No approval exists for this payment effect.")

        if not hmac.compare_digest(approval["token_hash"], supplied_hash):
            raise ApprovalError("Approval token is invalid.")

        if approval["consumed_at"] is not None:
            raise ApprovalError("Approval token has already been consumed.")

        expires_at = datetime.fromisoformat(approval["expires_at"])
        if current >= expires_at:
            raise ApprovalError("Approval token has expired.")

        effect = connection.execute(
            """
            SELECT *
            FROM payment_effects
            WHERE effect_id = ?
            """,
            (effect_id,),
        ).fetchone()

        if effect is None:
            raise ApprovalError("Approved payment effect no longer exists.")

        if effect["state"] != EffectState.INTENT.value:
            raise ApprovalError("Payment effect is no longer awaiting approval.")

        if not hmac.compare_digest(
            approval["request_hash"],
            effect["request_hash"],
        ):
            raise ApprovalError("Payment details changed after approval.")

        cursor = connection.execute(
            """
            UPDATE payment_approvals
            SET consumed_at = ?
            WHERE approval_id = ?
              AND consumed_at IS NULL
              AND expires_at > ?
            """,
            (
                current.isoformat(),
                approval["approval_id"],
                current.isoformat(),
            ),
        )

        if cursor.rowcount != 1:
            raise ApprovalError("Approval could not be consumed.")

        append_event(
            connection,
            db_path,
            entity_type="payment_approval",
            entity_id=approval["approval_id"],
            event_type="APPROVAL_CONSUMED",
            previous_state="ACTIVE",
            new_state="CONSUMED",
            payload={
                "effect_id": effect_id,
                "request_hash": approval["request_hash"],
            },
        )

        return dict(effect)

def consume_approval_and_mark_sending(
    db_path: str | Path,
    effect_id: str,
    token: str,
    *,
    now: datetime | None = None,
) -> dict:
    """Consume an approval and mark its effect SENDING in one transaction."""

    if not isinstance(token, str) or not token:
        raise ApprovalError("Approval token is invalid.")

    current = _utc_now(now)
    supplied_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()

    _initialize_approvals(db_path)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        try:
            kill_switch = connection.execute(
                """
                SELECT state
                FROM kill_switch
                WHERE singleton_id = 1
                """
            ).fetchone()
        except sqlite3.OperationalError as exc:
            raise ApprovalError(
                "Payment dispatch is blocked because kill-switch state is unavailable."
            ) from exc

        if kill_switch is None or kill_switch["state"] != "RUNNING":
            raise ApprovalError(
                "Payment dispatch is blocked because the kill switch is HALTED."
            )

        approval = connection.execute(
            """
            SELECT approval_id, token_hash, request_hash,
                   expires_at, consumed_at
            FROM payment_approvals
            WHERE effect_id = ?
            """,
            (effect_id,),
        ).fetchone()

        if approval is None:
            raise ApprovalError("No approval exists for this payment effect.")

        if not hmac.compare_digest(approval["token_hash"], supplied_hash):
            raise ApprovalError("Approval token is invalid.")

        if approval["consumed_at"] is not None:
            raise ApprovalError("Approval token has already been consumed.")

        if current >= datetime.fromisoformat(approval["expires_at"]):
            raise ApprovalError("Approval token has expired.")

        effect = connection.execute(
            """
            SELECT *
            FROM payment_effects
            WHERE effect_id = ?
            """,
            (effect_id,),
        ).fetchone()

        if effect is None:
            raise ApprovalError("Payment effect no longer exists.")

        if effect["state"] != EffectState.INTENT.value:
            raise ApprovalError("Payment effect is no longer awaiting approval.")

        if not hmac.compare_digest(
            approval["request_hash"],
            effect["request_hash"],
        ):
            raise ApprovalError("Payment details changed after approval.")

        now_text = current.isoformat()

        consumed = connection.execute(
            """
            UPDATE payment_approvals
            SET consumed_at = ?
            WHERE approval_id = ?
              AND consumed_at IS NULL
            """,
            (now_text, approval["approval_id"]),
        )

        if consumed.rowcount != 1:
            raise ApprovalError("Approval could not be consumed.")

        transitioned = connection.execute(
            """
            UPDATE payment_effects
            SET state = ?, updated_at = ?
            WHERE effect_id = ? AND state = ?
            """,
            (
                EffectState.SENDING.value,
                now_text,
                effect_id,
                EffectState.INTENT.value,
            ),
        )

        if transitioned.rowcount != 1:
            raise ApprovalError("Payment effect state changed unexpectedly.")

        updated = connection.execute(
            "SELECT * FROM payment_effects WHERE effect_id = ?",
            (effect_id,),
        ).fetchone()

        append_event(
            connection,
            db_path,
            entity_type="payment_approval",
            entity_id=approval["approval_id"],
            event_type="APPROVAL_CONSUMED",
            previous_state="ACTIVE",
            new_state="CONSUMED",
            payload={
                "effect_id": effect_id,
                "request_hash": approval["request_hash"],
            },
        )

        append_event(
            connection,
            db_path,
            entity_type="payment_effect",
            entity_id=effect_id,
            event_type="EFFECT_STATE_CHANGED",
            previous_state=EffectState.INTENT.value,
            new_state=EffectState.SENDING.value,
            payload={
                "approval_id": approval["approval_id"],
                "request_hash": effect["request_hash"],
            },
        )

        return dict(updated)
