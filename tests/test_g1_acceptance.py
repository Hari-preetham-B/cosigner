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


def test_good_unsigned_bill_requires_review(tmp_path, monkeypatch):
    monkeypatch.delenv("COSIGNER_DKIM_KEYS_FILE", raising=False)

    result = process_email(
        email_path=GOOD_EMAIL,
        db_path=tmp_path / "good.db",
    )

    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED
    assert result.policy_decision == PolicyDecision.REVIEW_REQUIRED
    assert result.auth_evidence.authenticated is False


def test_hostile_bill_requires_review(tmp_path, monkeypatch):
    monkeypatch.delenv("COSIGNER_DKIM_KEYS_FILE", raising=False)

    result = process_email(
        email_path=HOSTILE_EMAIL,
        db_path=tmp_path / "hostile.db",
    )

    assert result.bill.creditor_name == "Unknown Utilities"
    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED
    assert result.policy_decision == PolicyDecision.REVIEW_REQUIRED
    assert result.auth_evidence.authenticated is False
