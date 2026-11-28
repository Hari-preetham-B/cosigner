"""Tests for the tamper-evident audit chain."""

import sqlite3

import pytest

from cosigner.storage.audit import (
    AuditError,
    append_event,
    verify_audit_chain,
)
from cosigner.storage.database import get_connection


def append_sample(db_path, event_type="ITEM_CREATED"):
    with get_connection(db_path) as connection:
        return append_event(
            connection,
            db_path,
            entity_type="item",
            entity_id="ITEM-001",
            event_type=event_type,
            new_state="READY",
            payload={"amount_minor": 125000, "currency": "INR"},
        )


def test_appends_and_verifies_audit_event(tmp_path):
    db_path = tmp_path / "audit.db"

    event = append_sample(db_path)
    result = verify_audit_chain(db_path)

    assert event["event_type"] == "ITEM_CREATED"
    assert result["valid"] is True
    assert result["event_count"] == 1
    assert len(result["head_hash"]) == 64


def test_multiple_events_form_ordered_chain(tmp_path):
    db_path = tmp_path / "audit.db"

    append_sample(db_path, "ITEM_CREATED")
    append_sample(db_path, "ITEM_REVIEWED")
    append_sample(db_path, "ITEM_APPROVED")

    result = verify_audit_chain(db_path)

    assert result["event_count"] == 3
    assert result["valid"] is True


def test_modified_event_is_detected(tmp_path):
    db_path = tmp_path / "audit.db"
    append_sample(db_path)

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            UPDATE audit_events
            SET event_type = 'FORGED_EVENT'
            WHERE sequence = 1
            """
        )

    with pytest.raises(AuditError):
        verify_audit_chain(db_path)


def test_deleted_tail_event_is_detected_by_chain_head(tmp_path):
    db_path = tmp_path / "audit.db"
    append_sample(db_path)
    append_sample(db_path, "SECOND_EVENT")

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "DELETE FROM audit_events WHERE sequence = 2"
        )

    with pytest.raises(AuditError):
        verify_audit_chain(db_path)


def test_missing_key_with_existing_events_fails_closed(tmp_path):
    db_path = tmp_path / "audit.db"
    append_sample(db_path)

    key_path = db_path.with_name(db_path.name + ".audit.key")
    key_path.unlink()

    with pytest.raises(AuditError, match="missing"):
        verify_audit_chain(db_path)


def test_short_key_fails_closed(tmp_path):
    db_path = tmp_path / "audit.db"
    append_sample(db_path)

    key_path = db_path.with_name(db_path.name + ".audit.key")
    key_path.write_bytes(b"short")

    with pytest.raises(AuditError, match="invalid"):
        verify_audit_chain(db_path)


def test_payload_is_hashed_not_stored_in_plaintext(tmp_path):
    db_path = tmp_path / "audit.db"
    append_sample(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT payload_hash FROM audit_events"
        ).fetchone()

    assert len(row["payload_hash"]) == 64
    assert "125000" not in row["payload_hash"]
