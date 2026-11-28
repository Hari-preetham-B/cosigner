"""
SQLite storage for the G1 walking skeleton.

SQLite is the persistent store for bill processing records.
The full audit chain will be added in a later milestone.
"""

import json
import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path

from cosigner.models import (
    Bill,
    ItemState,
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.storage.audit import append_event, initialize_audit


@contextmanager
def get_connection(db_path: str | Path) -> Iterator[sqlite3.Connection]:
    """Provide a SQLite connection that always closes after use."""

    path = Path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)

    connection = sqlite3.connect(path, timeout=10)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")

    try:
        with connection:
            yield connection
    finally:
        connection.close()


def initialize_database(db_path: str | Path) -> None:
    """Create the G1 items table and enable SQLite WAL mode."""

    with get_connection(db_path) as connection:
        connection.execute("PRAGMA journal_mode = WAL")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS items (
                item_id TEXT PRIMARY KEY,
                source_id TEXT NOT NULL,
                creditor_name TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                currency TEXT NOT NULL CHECK (length(currency) = 3),
                due_date TEXT NOT NULL,
                invoice_reference TEXT NOT NULL,
                extraction_mode TEXT NOT NULL,
                evidence_json TEXT NOT NULL,
                validation_outcome TEXT NOT NULL,
                policy_decision TEXT NOT NULL,
                sender_auth_level TEXT NOT NULL,
                auth_evidence_json TEXT NOT NULL DEFAULT '{}',
                state TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        item_columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(items)"
            ).fetchall()
        }

        if "auth_evidence_json" not in item_columns:
            connection.execute(
                """
                ALTER TABLE items
                ADD COLUMN auth_evidence_json TEXT NOT NULL DEFAULT '{}'
                """
            )

        kill_switch_table_existed = connection.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table' AND name = 'kill_switch'
            """
        ).fetchone() is not None

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS kill_switch (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                state TEXT NOT NULL CHECK (state IN ('RUNNING', 'HALTED')),
                reason TEXT,
                halted_at TEXT,
                updated_at TEXT NOT NULL
            )
            """
        )

        # Seed RUNNING only when creating the table for the first time.
        # A missing row in an existing table is corruption, not permission
        # to resume payment dispatch.
        if not kill_switch_table_existed:
            now = datetime.now(timezone.utc).isoformat()
            connection.execute(
                """
                INSERT INTO kill_switch (
                    singleton_id, state, reason, halted_at, updated_at
                )
                VALUES (1, 'RUNNING', NULL, NULL, ?)
                """,
                (now,),
            )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS trusted_payees (
                payee_id TEXT PRIMARY KEY,
                creditor_name TEXT NOT NULL,
                creditor_name_normalized TEXT NOT NULL,
                currency TEXT NOT NULL CHECK (length(currency) = 3),
                beneficiary_name TEXT NOT NULL,
                account_identifier TEXT NOT NULL,
                active INTEGER NOT NULL CHECK (active IN (0, 1)),
                version INTEGER NOT NULL CHECK (version >= 1),
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS non_payment_effects (
                effect_id TEXT PRIMARY KEY,
                effect_type TEXT NOT NULL CHECK (effect_type IN ('CALENDAR_REMINDER_CREATE', 'DIGEST_WRITE')),
                source_id TEXT NOT NULL,
                content_sha256 TEXT NOT NULL,
                idempotency_key TEXT NOT NULL UNIQUE,
                payload_json TEXT NOT NULL,
                payload_hash TEXT NOT NULL,
                state TEXT NOT NULL CHECK (
                    state IN ('PENDING', 'DISPATCHING', 'SUCCEEDED', 'FAILED', 'UNCERTAIN')
                ),
                attempt_count INTEGER NOT NULL DEFAULT 0,
                attempt_id TEXT,
                dispatch_started_at TEXT,
                authorization_id TEXT,
                result_json TEXT,
                error_json TEXT,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_non_payment_effects_state
            ON non_payment_effects(state)
            """
        )

        initialize_audit(connection)


def save_item(
    db_path: str | Path,
    bill: Bill,
    validation_outcome: ValidationOutcome,
    policy_decision: PolicyDecision,
    sender_auth_level: SenderAuthLevel,
    auth_evidence: dict | None = None,
) -> None:
    """Persist a processed bill and its initial workflow state."""

    if policy_decision == PolicyDecision.REVIEW_REQUIRED:
        state = ItemState.REVIEW_REQUIRED
    elif policy_decision == PolicyDecision.PROCEED:
        state = ItemState.READY
    else:
        state = ItemState.FAILED

    now = datetime.now(timezone.utc).isoformat()

    evidence_json = json.dumps(
        [
            evidence.model_dump(mode="json")
            for evidence in bill.evidence
        ],
        ensure_ascii=False,
    )

    with get_connection(db_path) as connection:
        connection.execute(
            """
            INSERT INTO items (
                item_id,
                source_id,
                creditor_name,
                amount_minor,
                currency,
                due_date,
                invoice_reference,
                extraction_mode,
                evidence_json,
                validation_outcome,
                policy_decision,
                sender_auth_level,
                auth_evidence_json,
                state,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                bill.item_id,
                bill.source_id,
                bill.creditor_name,
                bill.amount_minor,
                bill.currency,
                bill.due_date.isoformat(),
                bill.invoice_reference,
                bill.extraction_mode.value,
                evidence_json,
                validation_outcome.value,
                policy_decision.value,
                sender_auth_level.value,
                json.dumps(auth_evidence or {}, ensure_ascii=False),
                state.value,
                now,
                now,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="item",
            entity_id=bill.item_id,
            event_type="ITEM_CREATED",
            new_state=state.value,
            payload={
                "source_id": bill.source_id,
                "creditor_name": bill.creditor_name,
                "amount_minor": bill.amount_minor,
                "currency": bill.currency,
                "invoice_reference": bill.invoice_reference,
                "validation_outcome": validation_outcome.value,
                "policy_decision": policy_decision.value,
                "sender_auth_level": sender_auth_level.value,
            },
        )


def list_items(db_path: str | Path) -> list[dict]:
    """Return all stored items, newest first."""

    with get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT *
            FROM items
            ORDER BY created_at DESC
            """
        ).fetchall()

    return [dict(row) for row in rows]


def get_item(
    db_path: str | Path,
    item_id: str,
) -> dict | None:
    """Retrieve one item by its internal identifier."""

    with get_connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT *
            FROM items
            WHERE item_id = ?
            """,
            (item_id,),
        ).fetchone()

    return dict(row) if row is not None else None