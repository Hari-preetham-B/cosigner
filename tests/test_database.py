import sqlite3

import pytest

from cosigner.extraction.stub_extractor import extract_bill_stub
from cosigner.ingestion.email_reader import read_eml
from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.storage.database import (
    get_connection,
    get_item,
    initialize_database,
    list_items,
    save_item,
)


SAMPLE_EMAIL = "data/sample_bills/electricity_bill.eml"


def create_sample_bill():
    email = read_eml(SAMPLE_EMAIL)
    return extract_bill_stub(email)


def test_initializes_database(tmp_path):
    db_path = tmp_path / "cosigner.db"

    initialize_database(db_path)

    assert db_path.exists()

    with sqlite3.connect(db_path) as connection:
        result = connection.execute(
            "PRAGMA journal_mode"
        ).fetchone()

        assert result[0].lower() == "wal"

        tables = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table'
            """
        ).fetchall()

    assert ("items",) in tables


def test_saves_and_retrieves_bill(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = create_sample_bill()

    save_item(
        db_path,
        bill,
        ValidationOutcome.VALID,
        PolicyDecision.PROCEED,
        SenderAuthLevel.E1_PINNED_DKIM,
    )

    stored_item = get_item(db_path, bill.item_id)

    assert stored_item is not None
    assert stored_item["creditor_name"] == "Example Utilities"
    assert stored_item["amount_minor"] == 125000
    assert stored_item["currency"] == "INR"
    assert stored_item["state"] == "READY"


def test_review_required_bill_gets_review_state(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = create_sample_bill()

    save_item(
        db_path,
        bill,
        ValidationOutcome.REVIEW_REQUIRED,
        PolicyDecision.REVIEW_REQUIRED,
        SenderAuthLevel.UNAUTHENTICATED,
    )

    stored_item = get_item(db_path, bill.item_id)

    assert stored_item is not None
    assert stored_item["state"] == "REVIEW_REQUIRED"


def test_list_items_returns_saved_records(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = create_sample_bill()

    save_item(
        db_path,
        bill,
        ValidationOutcome.VALID,
        PolicyDecision.PROCEED,
        SenderAuthLevel.E1_PINNED_DKIM,
    )

    items = list_items(db_path)

    assert len(items) == 1
    assert items[0]["item_id"] == bill.item_id


def test_duplicate_item_id_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = create_sample_bill()

    save_item(
        db_path,
        bill,
        ValidationOutcome.VALID,
        PolicyDecision.PROCEED,
        SenderAuthLevel.E1_PINNED_DKIM,
    )

    with pytest.raises(sqlite3.IntegrityError):
        save_item(
            db_path,
            bill,
            ValidationOutcome.VALID,
            PolicyDecision.PROCEED,
            SenderAuthLevel.E1_PINNED_DKIM,
        )

def test_get_connection_closes_connection_after_context(tmp_path):
    db_path = tmp_path / "connection_lifecycle.db"

    with get_connection(db_path) as connection:
        result = connection.execute("SELECT 1").fetchone()
        assert result[0] == 1

    with pytest.raises(sqlite3.ProgrammingError, match="closed database"):
        connection.execute("SELECT 1")

def test_migrates_legacy_items_table_without_losing_records(tmp_path):
    db_path = tmp_path / "legacy.db"

    with sqlite3.connect(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE items (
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
                state TEXT NOT NULL,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            INSERT INTO items (
                item_id, source_id, creditor_name, amount_minor,
                currency, due_date, invoice_reference, extraction_mode,
                evidence_json, validation_outcome, policy_decision,
                sender_auth_level, state, created_at, updated_at
            )
            VALUES (
                'legacy-item-1', 'legacy-source-1', 'Example Utilities',
                125000, 'INR', '2026-12-15', 'INV-LEGACY-001',
                'REGEX_STUB', '[]', 'VALID', 'REVIEW_REQUIRED',
                'UNAUTHENTICATED', 'REVIEW_REQUIRED',
                '2026-11-01T00:00:00+00:00',
                '2026-11-01T00:00:00+00:00'
            )
            """
        )

    initialize_database(db_path)

    with get_connection(db_path) as connection:
        columns = {
            row["name"]
            for row in connection.execute(
                "PRAGMA table_info(items)"
            ).fetchall()
        }

        row = connection.execute(
            """
            SELECT item_id, creditor_name, amount_minor,
                   state, auth_evidence_json
            FROM items
            WHERE item_id = ?
            """,
            ("legacy-item-1",),
        ).fetchone()

    assert "auth_evidence_json" in columns
    assert row is not None
    assert row["creditor_name"] == "Example Utilities"
    assert row["amount_minor"] == 125000
    assert row["state"] == "REVIEW_REQUIRED"
    assert row["auth_evidence_json"] == "{}"



def test_saving_bill_appends_audit_event_in_same_transaction(tmp_path):
    from cosigner.storage.audit import verify_audit_chain

    db_path = tmp_path / "audited.db"
    initialize_database(db_path)
    bill = create_sample_bill()

    save_item(
        db_path,
        bill,
        ValidationOutcome.VALID,
        PolicyDecision.PROCEED,
        SenderAuthLevel.E1_PINNED_DKIM,
    )

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 1

    with get_connection(db_path) as connection:
        event = connection.execute(
            "SELECT * FROM audit_events WHERE entity_id = ?",
            (bill.item_id,),
        ).fetchone()

    assert event is not None
    assert event["entity_type"] == "item"
    assert event["event_type"] == "ITEM_CREATED"
    assert event["new_state"] == "READY"


def test_bill_insert_rolls_back_when_audit_append_fails(tmp_path, monkeypatch):
    import cosigner.storage.database as database_module

    db_path = tmp_path / "audit-failure.db"
    initialize_database(db_path)
    bill = create_sample_bill()

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(database_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        save_item(
            db_path,
            bill,
            ValidationOutcome.VALID,
            PolicyDecision.PROCEED,
            SenderAuthLevel.E1_PINNED_DKIM,
        )

    assert get_item(db_path, bill.item_id) is None
