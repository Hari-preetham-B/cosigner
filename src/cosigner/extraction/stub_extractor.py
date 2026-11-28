"""
Deterministic stub extractor for the G1 walking skeleton.

This module establishes the extraction interface.
It does not perform real-world bill extraction.
All extracted values remain untrusted until independently validated.
"""

from datetime import date
import re
from uuid import uuid4

from cosigner.ingestion.email_reader import ParsedEmail
from cosigner.models import (
    Bill,
    EvidenceReference,
    ExtractionMode,
    SourceSegment,
)


def extract_bill_stub(email: ParsedEmail) -> Bill:
    """
    Extract a bill from a known synthetic sample email.

    This stub exists only to test the pipeline contract.
    Unsupported or incomplete input raises ValueError.
    """

    body = email.body_text

    creditor_match = re.search(
        r"^Creditor:\s*(.+?)\s*$",
        body,
        re.IGNORECASE | re.MULTILINE,
    )

    reference_match = re.search(
        r"^Invoice Reference:\s*(.+?)\s*$",
        body,
        re.IGNORECASE | re.MULTILINE,
    )

    amount_match = re.search(
        r"^Amount Due:\s*([A-Z]{3})\s*([\d,]+)\.(\d{2})\s*$",
        body,
        re.IGNORECASE | re.MULTILINE,
    )

    due_date_match = re.search(
        r"^Due Date:\s*(\d{4}-\d{2}-\d{2})\s*$",
        body,
        re.IGNORECASE | re.MULTILINE,
    )

    if not all(
        (
            creditor_match,
            reference_match,
            amount_match,
            due_date_match,
        )
    ):
        raise ValueError("Stub extractor could not identify all required bill fields")

    creditor_name = creditor_match.group(1).strip()
    invoice_reference = reference_match.group(1).strip()

    currency = amount_match.group(1).upper()
    whole_units = int(amount_match.group(2).replace(",", ""))
    minor_units = int(amount_match.group(3))
    amount_minor = whole_units * 100 + minor_units

    due_date = date.fromisoformat(due_date_match.group(1))

    evidence = [
        EvidenceReference(
            field_name="creditor_name",
            extracted_value=creditor_name,
            source_text=creditor_match.group(0),
            source_segment=SourceSegment.BODY_VISIBLE,
            extractor_identity="G1_STUB_EXTRACTOR",
            deterministic_value=creditor_name,
        ),
        EvidenceReference(
            field_name="invoice_reference",
            extracted_value=invoice_reference,
            source_text=reference_match.group(0),
            source_segment=SourceSegment.BODY_VISIBLE,
            extractor_identity="G1_STUB_EXTRACTOR",
            deterministic_value=invoice_reference,
        ),
        EvidenceReference(
            field_name="amount_minor",
            extracted_value=amount_minor,
            source_text=amount_match.group(0),
            source_segment=SourceSegment.BODY_VISIBLE,
            extractor_identity="G1_STUB_EXTRACTOR",
            deterministic_value=amount_minor,
        ),
        EvidenceReference(
            field_name="due_date",
            extracted_value=due_date.isoformat(),
            source_text=due_date_match.group(0),
            source_segment=SourceSegment.BODY_VISIBLE,
            extractor_identity="G1_STUB_EXTRACTOR",
            deterministic_value=due_date.isoformat(),
        ),
    ]

    return Bill(
        item_id=str(uuid4()),
        source_id=email.source_id,
        creditor_name=creditor_name,
        amount_minor=amount_minor,
        currency=currency,
        due_date=due_date,
        invoice_reference=invoice_reference,
        extraction_mode=ExtractionMode.RULES_ONLY,
        evidence=evidence,
    )