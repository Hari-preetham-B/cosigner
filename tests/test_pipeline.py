from pathlib import Path

import pytest

from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.pipeline.processor import process_email
from cosigner.storage.database import get_item


SAMPLE_EMAIL = Path("data/sample_bills/electricity_bill.eml")


def test_processes_sample_with_default_authentication(tmp_path):
    db_path = tmp_path / "cosigner.db"

    result = process_email(SAMPLE_EMAIL, db_path)

    assert result.bill.creditor_name == "Example Utilities"
    assert result.bill.amount_minor == 125000
    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED
    assert result.policy_decision == PolicyDecision.REVIEW_REQUIRED

    stored_item = get_item(db_path, result.bill.item_id)

    assert stored_item is not None
    assert stored_item["state"] == "REVIEW_REQUIRED"


@pytest.mark.parametrize(
    "auth_level",
    [
        SenderAuthLevel.E1_PINNED_DKIM,
        SenderAuthLevel.E2_CHANNEL_ATTESTED,
    ],
)
def test_valid_authenticated_sample_can_proceed(tmp_path, auth_level):
    db_path = tmp_path / "cosigner.db"

    result = process_email(
        SAMPLE_EMAIL,
        db_path,
        sender_auth_level=auth_level,
    )

    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.policy_decision == PolicyDecision.PROCEED

    stored_item = get_item(db_path, result.bill.item_id)

    assert stored_item is not None
    assert stored_item["state"] == "READY"


def test_incomplete_email_does_not_create_database_record(tmp_path):
    incomplete_file = tmp_path / "incomplete.eml"
    db_path = tmp_path / "cosigner.db"

    incomplete_file.write_text(
        "From: sender@example.com\n"
        "Subject: Incomplete bill\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Creditor: Example Utilities\n"
        "Amount Due: INR 1,250.00\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="could not identify all required bill fields"):
        process_email(incomplete_file, db_path)

    assert not db_path.exists()