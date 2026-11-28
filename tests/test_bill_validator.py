from pathlib import Path

from cosigner.extraction.stub_extractor import extract_bill_stub
from cosigner.ingestion.email_reader import read_eml
from cosigner.models import (
    SourceSegment,
    ValidationOutcome,
)
from cosigner.validation.bill_validator import validate_bill


SAMPLE_EMAIL = Path("data/sample_bills/electricity_bill.eml")


def get_sample():
    email = read_eml(SAMPLE_EMAIL)
    bill = extract_bill_stub(email)
    return email, bill


def test_accepts_valid_sample_bill():
    email, bill = get_sample()

    result = validate_bill(bill, email)

    assert result == ValidationOutcome.VALID


def test_rejects_bill_with_wrong_source_id():
    email, bill = get_sample()
    modified_bill = bill.model_copy(
        update={"source_id": "different-email.eml"}
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED


def test_rejects_tampered_amount():
    email, bill = get_sample()
    modified_bill = bill.model_copy(
        update={"amount_minor": 999999}
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED


def test_rejects_evidence_not_found_in_email():
    email, bill = get_sample()

    modified_evidence = bill.evidence[0].model_copy(
        update={"source_text": "Creditor: Fake Utilities"}
    )
    modified_bill = bill.model_copy(
        update={
            "evidence": [
                modified_evidence,
                *bill.evidence[1:],
            ]
        }
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED


def test_rejects_duplicate_evidence_fields():
    email, bill = get_sample()
    modified_bill = bill.model_copy(
        update={"evidence": bill.evidence + [bill.evidence[0]]}
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED


def test_rejects_missing_evidence_fields():
    email, bill = get_sample()
    modified_bill = bill.model_copy(
        update={"evidence": bill.evidence[:-1]}
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED


def test_rejects_unsupported_evidence_segment():
    email, bill = get_sample()

    modified_evidence = bill.evidence[0].model_copy(
        update={"source_segment": SourceSegment.BODY_HIDDEN}
    )
    modified_bill = bill.model_copy(
        update={
            "evidence": [
                modified_evidence,
                *bill.evidence[1:],
            ]
        }
    )

    result = validate_bill(modified_bill, email)

    assert result == ValidationOutcome.REVIEW_REQUIRED