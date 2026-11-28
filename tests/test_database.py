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