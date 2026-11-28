"""Tamper-evident, transaction-aware audit chain."""

import hashlib
import hmac
import json
import os
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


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
    """Create audit tables and apply additive migrations without committing caller's transaction."""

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
            event_hmac TEXT NOT NULL,
            payload_json TEXT
        )
        """
    )

    # Additive migration: check if payload_json column exists
    columns = {
        row["name"]
        for row in connection.execute("PRAGMA table_info(audit_events)").fetchall()
    }
    if "payload_json" not in columns:
        connection.execute("ALTER TABLE audit_events ADD COLUMN payload_json TEXT")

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

    canonical_payload = _canonical(payload or {})
    payload_hash = hashlib.sha256(
        canonical_payload.encode("utf-8")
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
            previous_event_hash, event_hash, event_hmac, payload_json
        )
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
            canonical_payload,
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

    return {**event_data, "event_hash": event_hash, "event_hmac": event_hmac, "payload_json": canonical_payload}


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


def get_events(
    db_path: str | Path,
    start_sequence: int = 1,
    end_sequence: int | None = None,
) -> list[dict]:
    """Retrieve persisted audit events in sequential order from a read-only query."""

    path = Path(db_path)
    if not path.exists():
        raise AuditError("Audit database does not exist.")

    connection = sqlite3.connect(path)
    connection.row_factory = sqlite3.Row
    try:
        query = "SELECT * FROM audit_events WHERE sequence >= ?"
        params: list[Any] = [start_sequence]
        if end_sequence is not None:
            query += " AND sequence <= ?"
            params.append(end_sequence)
        query += " ORDER BY sequence ASC"
        return [dict(r) for r in connection.execute(query, params).fetchall()]
    except sqlite3.Error as exc:
        raise AuditError("Failed to retrieve audit events.") from exc
    finally:
        connection.close()


def export_audit_jsonl(
    db_path: str | Path,
    destination: str | Path,
    *,
    audit_key: bytes | None = None,
) -> dict:
    """Export audit records to a verified UTF-8 JSON Lines file with manifest."""

    path = Path(db_path)
    dest_path = Path(destination)
    dest_path.parent.mkdir(parents=True, exist_ok=True)

    verification = verify_audit_chain(path)
    events = get_events(path)

    temp_path = dest_path.with_name(f"{dest_path.name}.tmp.{secrets.token_hex(8)}")
    try:
        with temp_path.open("w", encoding="utf-8") as f:
            for event in events:
                record = {
                    "record_type": "event",
                    "sequence": event["sequence"],
                    "event_id": event["event_id"],
                    "occurred_at": event["occurred_at"],
                    "entity_type": event["entity_type"],
                    "entity_id": event["entity_id"],
                    "event_type": event["event_type"],
                    "previous_state": event["previous_state"],
                    "new_state": event["new_state"],
                    "payload_hash": event["payload_hash"],
                    "previous_event_hash": event["previous_event_hash"],
                    "event_hash": event["event_hash"],
                    "event_hmac": event["event_hmac"],
                    "payload_json": event.get("payload_json"),
                    "serialization_version": "canonical-json-v1",
                    "payload_hash_algorithm": "sha256",
                    "event_hash_algorithm": "sha256",
                    "hmac_algorithm": "hmac-sha256",
                }
                f.write(json.dumps(record, separators=(",", ":"), ensure_ascii=False) + "\n")

            manifest = {
                "record_type": "manifest",
                "export_schema_version": "1.0.0",
                "event_count": len(events),
                "first_sequence": events[0]["sequence"] if events else None,
                "last_sequence": events[-1]["sequence"] if events else None,
                "head_hash": verification["head_hash"],
                "serialization_version": "canonical-json-v1",
                "payload_hash_algorithm": "sha256",
                "event_hash_algorithm": "sha256",
                "hmac_algorithm": "hmac-sha256",
            }
            f.write(json.dumps(manifest, separators=(",", ":"), ensure_ascii=False) + "\n")

        file_bytes = temp_path.read_bytes()
        file_sha256 = hashlib.sha256(file_bytes).hexdigest()

        # Independently verify the generated temp file
        verify_result = verify_audit_jsonl(temp_path, key=audit_key)
        if not verify_result["valid"]:
            raise AuditError("Exported audit JSONL file verification failed.")

        temp_path.replace(dest_path)
        return {
            "destination": str(dest_path),
            "event_count": len(events),
            "file_sha256": file_sha256,
            "chain_verified": verify_result["chain_verified"],
            "hmac_verified": verify_result.get("hmac_verified"),
        }
    except Exception:
        if temp_path.exists():
            try:
                temp_path.unlink()
            except OSError:
                pass
        raise


def verify_audit_jsonl(
    jsonl_path: str | Path,
    key: bytes | None = None,
) -> dict:
    """Verify an exported audit JSONL file independently without SQLite database access."""

    path = Path(jsonl_path)
    if not path.is_file():
        raise AuditError(f"Exported JSONL file not found: {path}")

    events = []
    manifest = None

    with path.open("r", encoding="utf-8") as f:
        for line_num, line in enumerate(f, start=1):
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError as exc:
                raise AuditError(f"Line {line_num} in JSONL is invalid JSON: {exc}")

            rec_type = record.get("record_type")
            if rec_type == "event":
                if manifest is not None:
                    raise AuditError("Event encountered after manifest in JSONL export.")
                events.append(record)
            elif rec_type == "manifest":
                if manifest is not None:
                    raise AuditError("Duplicate manifest record in JSONL export.")
                manifest = record
            else:
                raise AuditError(f"Unknown record_type '{rec_type}' at line {line_num}")

    if manifest is None:
        raise AuditError("Export manifest record is missing from JSONL file.")

    if manifest["event_count"] != len(events):
        raise AuditError(
            f"Manifest event count {manifest['event_count']} does not match events {len(events)}"
        )

    previous_hash = GENESIS_HASH
    hmac_verified = True if key is not None else None

    for expected_seq, ev in enumerate(events, start=1):
        if ev["sequence"] != expected_seq:
            raise AuditError(f"Audit event sequence jump or mismatch at sequence {ev['sequence']}")

        if not hmac.compare_digest(ev["previous_event_hash"], previous_hash):
            raise AuditError(f"Audit hash chain broken at sequence {expected_seq}")

        event_data = {
            "sequence": ev["sequence"],
            "event_id": ev["event_id"],
            "occurred_at": ev["occurred_at"],
            "entity_type": ev["entity_type"],
            "entity_id": ev["entity_id"],
            "event_type": ev["event_type"],
            "previous_state": ev["previous_state"],
            "new_state": ev["new_state"],
            "payload_hash": ev["payload_hash"],
            "previous_event_hash": ev["previous_event_hash"],
        }
        recomputed_hash = hashlib.sha256(_canonical(event_data).encode("utf-8")).hexdigest()
        if not hmac.compare_digest(ev["event_hash"], recomputed_hash):
            raise AuditError(f"Audit event hash mismatch at sequence {expected_seq}")

        if ev.get("payload_json") is not None:
            # Recheck payload hash
            payload_stored = ev["payload_json"]
            recomputed_p_hash = hashlib.sha256(payload_stored.encode("utf-8")).hexdigest()
            if not hmac.compare_digest(ev["payload_hash"], recomputed_p_hash):
                raise AuditError(f"Payload JSON hash mismatch at sequence {expected_seq}")

        if key is not None:
            expected_hmac = hmac.new(key, recomputed_hash.encode("ascii"), hashlib.sha256).hexdigest()
            if not hmac.compare_digest(ev["event_hmac"], expected_hmac):
                raise AuditError(f"Audit event HMAC verification failed at sequence {expected_seq}")

        previous_hash = recomputed_hash

    if not hmac.compare_digest(manifest["head_hash"], previous_hash):
        raise AuditError("Manifest head_hash does not match recomputed chain head.")

    return {
        "valid": True,
        "chain_verified": True,
        "hmac_verified": hmac_verified,
        "event_count": len(events),
        "head_hash": previous_hash,
    }
