"""Tamper-evident, transaction-aware audit chain."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path


class AuditError(RuntimeError):
    """Raised when audit integrity or availability cannot be established."""


GENESIS_HASH = "0" * 64


def _canonical(value: dict) -> str:
    return json.dumps(
        value,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )


def _key_path(db_path: str | Path) -> Path:
    path = Path(db_path)
    return path.with_name(path.name + ".audit.key")


def _load_key(db_path: str | Path, connection: sqlite3.Connection) -> bytes:
    path = _key_path(db_path)

    if path.exists():
        try:
            key = path.read_bytes()
        except OSError as exc:
            raise AuditError("Audit signing key is unavailable.") from exc

        if len(key) < 32:
            raise AuditError("Audit signing key is invalid.")
        return key

    try:
        count = connection.execute(
            "SELECT COUNT(*) FROM audit_events"
        ).fetchone()[0]
    except sqlite3.Error as exc:
        raise AuditError("Audit storage is unavailable.") from exc

    if count:
        raise AuditError(
            "Audit signing key is missing. Audit operations are blocked."
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_bytes(32)

    try:
        with path.open("xb") as key_file:
            key_file.write(key)
            key_file.flush()
            os.fsync(key_file.fileno())
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    except FileExistsError:
        try:
            key = path.read_bytes()
        except OSError as exc:
            raise AuditError("Audit signing key is unavailable.") from exc

    if len(key) < 32:
        raise AuditError("Audit signing key is invalid.")

    return key


def initialize_audit(connection: sqlite3.Connection) -> None:
    """Create audit tables without committing the caller's transaction."""

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_events (
            sequence INTEGER PRIMARY KEY AUTOINCREMENT,
            event_id TEXT NOT NULL UNIQUE,
            occurred_at TEXT NOT NULL,
            entity_type TEXT NOT NULL,
            entity_id TEXT NOT NULL,
            event_type TEXT NOT NULL,
            previous_state TEXT,
            new_state TEXT,
            payload_hash TEXT NOT NULL,
            previous_event_hash TEXT NOT NULL,
            event_hash TEXT NOT NULL UNIQUE,
            event_hmac TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_state (
            singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
            last_sequence INTEGER NOT NULL,
            head_hash TEXT NOT NULL
        )
        """
    )

    connection.execute(
        """
        INSERT OR IGNORE INTO audit_state (
            singleton_id, last_sequence, head_hash
        )
        VALUES (1, 0, ?)
        """,
        (GENESIS_HASH,),
    )


def append_event(
    connection: sqlite3.Connection,
    db_path: str | Path,
    *,
    entity_type: str,
    entity_id: str,
    event_type: str,
    previous_state: str | None = None,
    new_state: str | None = None,
    payload: dict | None = None,
) -> dict:
    """Append an event inside the caller's existing SQLite transaction."""

    for name, value in (
        ("entity_type", entity_type),
        ("entity_id", entity_id),
        ("event_type", event_type),
    ):
        if not isinstance(value, str) or not value.strip():
            raise ValueError(f"{name} must be a non-empty string.")

    initialize_audit(connection)
    key = _load_key(db_path, connection)

    state = connection.execute(
        """
        SELECT last_sequence, head_hash
        FROM audit_state
        WHERE singleton_id = 1
        """
    ).fetchone()

    if state is None:
        raise AuditError("Audit chain state is missing.")

    sequence = state["last_sequence"] + 1
    previous_hash = state["head_hash"]
    occurred_at = datetime.now(timezone.utc).isoformat()
    event_id = secrets.token_hex(16)

    payload_hash = hashlib.sha256(
        _canonical(payload or {}).encode("utf-8")
    ).hexdigest()

    event_data = {
        "sequence": sequence,
        "event_id": event_id,
        "occurred_at": occurred_at,
        "entity_type": entity_type,
        "entity_id": entity_id,
        "event_type": event_type,
        "previous_state": previous_state,
        "new_state": new_state,
        "payload_hash": payload_hash,
        "previous_event_hash": previous_hash,
    }

    event_hash = hashlib.sha256(
        _canonical(event_data).encode("utf-8")
    ).hexdigest()

    event_hmac = hmac.new(
        key,
        event_hash.encode("ascii"),
        hashlib.sha256,
    ).hexdigest()

    connection.execute(
        """
        INSERT INTO audit_events (
            sequence, event_id, occurred_at, entity_type, entity_id,
            event_type, previous_state, new_state, payload_hash,
            previous_event_hash, event_hash, event_hmac
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            sequence,
            event_id,
            occurred_at,
            entity_type,
            entity_id,
            event_type,
            previous_state,
            new_state,
            payload_hash,
            previous_hash,
            event_hash,
            event_hmac,
        ),
    )

    connection.execute(
        """
        UPDATE audit_state
        SET last_sequence = ?, head_hash = ?
        WHERE singleton_id = 1
        """,
        (sequence, event_hash),
    )

    return {**event_data, "event_hash": event_hash, "event_hmac": event_hmac}


def verify_audit_chain(db_path: str | Path) -> dict:
    """Verify event ordering, hashes, HMACs and the persisted chain head."""

    path = Path(db_path)

    if not path.exists():
        raise AuditError("Audit database does not exist.")

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row

    try:
        tables = {
            row["name"]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }

        if not {"audit_events", "audit_state"}.issubset(tables):
            raise AuditError("Audit chain has not been initialized.")

        key = _load_key(path, connection)

        state = connection.execute(
            """
            SELECT last_sequence, head_hash
            FROM audit_state
            WHERE singleton_id = 1
            """
        ).fetchone()

        if state is None:
            raise AuditError("Audit chain head is missing.")

        rows = connection.execute(
            "SELECT * FROM audit_events ORDER BY sequence"
        ).fetchall()

        previous_hash = GENESIS_HASH

        for expected_sequence, row in enumerate(rows, start=1):
            if row["sequence"] != expected_sequence:
                raise AuditError("Audit sequence is incomplete or reordered.")

            if not hmac.compare_digest(
                row["previous_event_hash"], previous_hash
            ):
                raise AuditError("Audit hash chain is broken.")

            event_data = {
                "sequence": row["sequence"],
                "event_id": row["event_id"],
                "occurred_at": row["occurred_at"],
                "entity_type": row["entity_type"],
                "entity_id": row["entity_id"],
                "event_type": row["event_type"],
                "previous_state": row["previous_state"],
                "new_state": row["new_state"],
                "payload_hash": row["payload_hash"],
                "previous_event_hash": row["previous_event_hash"],
            }

            expected_hash = hashlib.sha256(
                _canonical(event_data).encode("utf-8")
            ).hexdigest()

            if not hmac.compare_digest(row["event_hash"], expected_hash):
                raise AuditError("Audit event hash verification failed.")

            expected_hmac = hmac.new(
                key,
                expected_hash.encode("ascii"),
                hashlib.sha256,
            ).hexdigest()

            if not hmac.compare_digest(row["event_hmac"], expected_hmac):
                raise AuditError("Audit event authentication failed.")

            previous_hash = expected_hash

        if state["last_sequence"] != len(rows):
            raise AuditError("Audit chain head sequence does not match events.")

        if not hmac.compare_digest(state["head_hash"], previous_hash):
            raise AuditError("Audit chain head hash does not match events.")

        return {
            "valid": True,
            "event_count": len(rows),
            "head_hash": previous_hash,
        }

    except sqlite3.Error as exc:
        raise AuditError("Audit storage could not be verified.") from exc
    finally:
        connection.close()
