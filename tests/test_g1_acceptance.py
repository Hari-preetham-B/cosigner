from pathlib import Path

from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.pipeline.processor import process_email


PROJECT_ROOT = Path(__file__).resolve().parents[1]

GOOD_EMAIL = (
    PROJECT_ROOT
    / "data"
    / "sample_bills"
    / "electricity_bill.eml"
)

HOSTILE_EMAIL = (
    PROJECT_ROOT
    / "data"
    / "sample_bills"
    / "hostile_bill.eml"
)


def test_good_bill_with_simulated_authenticated_sender_proceeds(tmp_path):
    result = process_email(
        email_path=GOOD_EMAIL,
        db_path=tmp_path / "good.db",
        sender_auth_level=SenderAuthLevel.E1_PINNED_DKIM,
    )

    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.policy_decision == PolicyDecision.PROCEED


def test_hostile_bill_requires_review(tmp_path):
    result = process_email(
        email_path=HOSTILE_EMAIL,
        db_path=tmp_path / "hostile.db",
        sender_auth_level=SenderAuthLevel.UNAUTHENTICATED,
    )

    assert result.bill.creditor_name == "Unknown Utilities"
    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.policy_decision == PolicyDecision.REVIEW_REQUIRED