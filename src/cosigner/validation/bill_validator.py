"""
Independent deterministic validation of extracted bills.

The validator checks that evidence exists in the original email
and that each extracted value matches its deterministic value.
"""

from datetime import date
import re

from cosigner.extraction.stub_extractor import extract_bill_stub
from cosigner.ingestion.email_reader import ParsedEmail
from cosigner.models import (
    Bill,
    SourceSegment,
    ValidationOutcome,
)


def validate_bill(
    bill: Bill,
    email: ParsedEmail,
) -> ValidationOutcome:
    """
    Validate a bill against its original parsed email.

    Any missing, conflicting, or unsupported evidence requires review.
    This validator does not authorise payment.
    """

    if bill.source_id != email.source_id:
        return ValidationOutcome.REVIEW_REQUIRED

    required_fields = {
        "creditor_name",
        "invoice_reference",
        "amount_minor",
        "due_date",
    }

    evidence_by_field = {}

    for evidence in bill.evidence:
        if evidence.field_name in evidence_by_field:
            return ValidationOutcome.REVIEW_REQUIRED

        evidence_by_field[evidence.field_name] = evidence

    if set(evidence_by_field) != required_fields:
        return ValidationOutcome.REVIEW_REQUIRED

    for field_name, evidence in evidence_by_field.items():
        if evidence.source_segment != SourceSegment.BODY_VISIBLE:
            return ValidationOutcome.REVIEW_REQUIRED

        if evidence.extractor_identity != "G1_STUB_EXTRACTOR":
            return ValidationOutcome.REVIEW_REQUIRED

        if not evidence.source_text:
            return ValidationOutcome.REVIEW_REQUIRED

        if evidence.source_text not in email.body_text:
            return ValidationOutcome.REVIEW_REQUIRED

        if evidence.extracted_value != evidence.deterministic_value:
            return ValidationOutcome.REVIEW_REQUIRED

        if field_name == "creditor_name":
            if evidence.extracted_value != bill.creditor_name:
                return ValidationOutcome.REVIEW_REQUIRED

        elif field_name == "invoice_reference":
            if evidence.extracted_value != bill.invoice_reference:
                return ValidationOutcome.REVIEW_REQUIRED

        elif field_name == "amount_minor":
            if (
                type(evidence.extracted_value) is not int
                or evidence.extracted_value != bill.amount_minor
            ):
                return ValidationOutcome.REVIEW_REQUIRED

        elif field_name == "due_date":
            try:
                evidence_date = date.fromisoformat(
                    evidence.extracted_value
                )
            except (TypeError, ValueError):
                return ValidationOutcome.REVIEW_REQUIRED

            if evidence_date != bill.due_date:
                return ValidationOutcome.REVIEW_REQUIRED

    # Independently re-extract the known sample using deterministic rules.
    # Compare the resulting financial fields with the supplied bill.
    try:
        independently_extracted = extract_bill_stub(email)
    except (ValueError, TypeError):
        return ValidationOutcome.REVIEW_REQUIRED

    if (
        independently_extracted.creditor_name != bill.creditor_name
        or independently_extracted.invoice_reference != bill.invoice_reference
        or independently_extracted.amount_minor != bill.amount_minor
        or independently_extracted.currency != bill.currency
        or independently_extracted.due_date != bill.due_date
    ):
        return ValidationOutcome.REVIEW_REQUIRED

    return ValidationOutcome.VALID