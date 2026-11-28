
import pytest
from pydantic import ValidationError

from cosigner.models import (
    Bill,
    CosignerBaseModel,
    EvidenceReference,
    ExtractionMode,
    ItemState,
    PolicyDecision,
    SenderAuthLevel,
    SourceSegment,
    ValidationOutcome,
)


def test_cosigner_base_model_can_be_created():
    model = CosignerBaseModel()

    assert isinstance(model, CosignerBaseModel)


def make_valid_evidence():
    return EvidenceReference(
        field_name="amount_minor",
        extracted_value=125000,
        source_text="Total due: INR 1,250.00",
        source_segment=SourceSegment.BODY_VISIBLE,
        extractor_identity="rules-v1",
        deterministic_value=125000,
    )


def make_valid_bill(**overrides):
    data = {
        "item_id": "item-001",
        "source_id": "email-001",
        "creditor_name": "Example Utilities",
        "amount_minor": 125000,
        "currency": "INR",
        "due_date": "2026-12-15",
        "invoice_reference": "INV-001",
        "extraction_mode": ExtractionMode.RULES_ONLY,
        "evidence": [make_valid_evidence()],
    }
    data.update(overrides)
    return Bill(**data)


def test_valid_bill_can_be_created():
    bill = make_valid_bill()

    assert bill.amount_minor == 125000
    assert bill.currency == "INR"
    assert bill.extraction_mode == ExtractionMode.RULES_ONLY


@pytest.mark.parametrize("amount", [0, -1, -100])
def test_bill_rejects_non_positive_amount(amount):
    with pytest.raises(ValidationError):
        make_valid_bill(amount_minor=amount)


@pytest.mark.parametrize("amount", [12.5, "125000", True])
def test_bill_rejects_non_integer_amount(amount):
    with pytest.raises(ValidationError):
        make_valid_bill(amount_minor=amount)


@pytest.mark.parametrize("currency", ["inr", "IN", "INRR", "123", ""])
def test_bill_rejects_invalid_currency(currency):
    with pytest.raises(ValidationError):
        make_valid_bill(currency=currency)


def test_bill_rejects_missing_evidence():
    with pytest.raises(ValidationError):
        make_valid_bill(evidence=[])


def test_bill_rejects_unknown_fields():
    with pytest.raises(ValidationError):
        make_valid_bill(unexpected_field="not-allowed")


def test_evidence_rejects_empty_source_text():
    with pytest.raises(ValidationError):
        EvidenceReference(
            field_name="amount_minor",
            extracted_value=100,
            source_text="",
            source_segment=SourceSegment.BODY_VISIBLE,
            extractor_identity="rules-v1",
            deterministic_value=100,
        )


def test_contract_enums_have_expected_values():
    assert len(ExtractionMode) == 4
    assert len(ItemState) == 11
    assert len(SenderAuthLevel) == 3
    assert len(ValidationOutcome) == 3
    assert len(PolicyDecision) == 3


@pytest.mark.parametrize("currency", ["INR", "USD", "EUR", "GBP"])
def test_bill_accepts_supported_payment_currencies(currency):
    bill = make_valid_bill(currency=currency)
    assert bill.currency == currency


@pytest.mark.parametrize(
    "currency",
    ["XXX", "XTS", "XAU", "DEM", "ABC", "inr", "IN", "INR1"],
)
def test_bill_rejects_unsupported_payment_currencies(currency):
    with pytest.raises(ValidationError):
        make_valid_bill(currency=currency)
