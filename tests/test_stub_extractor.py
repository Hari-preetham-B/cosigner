from pathlib import Path

import pytest

from cosigner.extraction.stub_extractor import extract_bill_stub
from cosigner.ingestion.email_reader import read_eml
from cosigner.models import ExtractionMode, SourceSegment


SAMPLE_EMAIL = Path("data/sample_bills/electricity_bill.eml")


def test_extracts_sample_bill():
    email = read_eml(SAMPLE_EMAIL)

    bill = extract_bill_stub(email)

    assert bill.source_id == "electricity_bill.eml"
    assert bill.creditor_name == "Example Utilities"
    assert bill.amount_minor == 125000
    assert bill.currency == "INR"
    assert bill.due_date.isoformat() == "2026-12-15"
    assert bill.invoice_reference == "EU-2026-001"
    assert bill.extraction_mode == ExtractionMode.RULES_ONLY


def test_extraction_includes_evidence():
    email = read_eml(SAMPLE_EMAIL)

    bill = extract_bill_stub(email)

    evidence_by_field = {
        evidence.field_name: evidence
        for evidence in bill.evidence
    }

    assert set(evidence_by_field) == {
        "creditor_name",
        "invoice_reference",
        "amount_minor",
        "due_date",
    }

    for evidence in bill.evidence:
        assert evidence.source_text
        assert evidence.source_segment == SourceSegment.BODY_VISIBLE
        assert evidence.extractor_identity == "G1_STUB_EXTRACTOR"
        assert evidence.extracted_value == evidence.deterministic_value


def test_rejects_email_missing_required_fields(tmp_path):
    incomplete_file = tmp_path / "incomplete.eml"

    incomplete_file.write_text(
        "From: sender@example.com\n"
        "Subject: Incomplete bill\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Creditor: Example Utilities\n"
        "Amount Due: INR 1,250.00\n",
        encoding="utf-8",
    )

    email = read_eml(incomplete_file)

    with pytest.raises(ValueError, match="could not identify all required bill fields"):
        extract_bill_stub(email)