"""
Cosigner foundational data models.

These models define the validated contracts used by
the bill ingestion and processing pipeline.
"""

from datetime import date
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, field_validator

from cosigner.currency import is_supported_payment_currency


class CosignerBaseModel(BaseModel):
    """Shared strict configuration for all Cosigner models."""

    model_config = ConfigDict(
        extra="forbid",
        validate_assignment=True,
        str_strip_whitespace=True,
    )


class ExtractionMode(StrEnum):
    LIVE_LLM = "LIVE_LLM"
    REPLAY = "REPLAY"
    RULES_ONLY = "RULES_ONLY"
    NONE = "NONE"


class SourceSegment(StrEnum):
    HEADER_FROM = "HEADER_FROM"
    HEADER_SUBJECT = "HEADER_SUBJECT"
    BODY_VISIBLE = "BODY_VISIBLE"
    BODY_QUOTED = "BODY_QUOTED"
    BODY_HIDDEN = "BODY_HIDDEN"
    ATTACHMENT = "ATTACHMENT"


class SenderAuthLevel(StrEnum):
    UNAUTHENTICATED = "UNAUTHENTICATED"
    E1_PINNED_DKIM = "E1_PINNED_DKIM"
    E2_CHANNEL_ATTESTED = "E2_CHANNEL_ATTESTED"


class ValidationOutcome(StrEnum):
    VALID = "VALID"
    INVALID = "INVALID"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"


class PolicyDecision(StrEnum):
    PROCEED = "PROCEED"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    BLOCK = "BLOCK"


class ItemState(StrEnum):
    RECEIVED = "RECEIVED"
    EXTRACTING = "EXTRACTING"
    VALIDATING = "VALIDATING"
    REVIEW_REQUIRED = "REVIEW_REQUIRED"
    READY = "READY"
    APPROVAL_PENDING = "APPROVAL_PENDING"
    APPROVED = "APPROVED"
    PAYING = "PAYING"
    COMPLETED = "COMPLETED"
    FAILED = "FAILED"
    CANCELLED = "CANCELLED"


class EvidenceReference(CosignerBaseModel):
    """Evidence supporting an extracted bill field."""

    field_name: str = Field(min_length=1)
    extracted_value: Any
    source_text: str = Field(min_length=1)
    source_segment: SourceSegment
    extractor_identity: str = Field(min_length=1)
    deterministic_value: Any


class Bill(CosignerBaseModel):
    """Validated representation of an extracted bill."""

    item_id: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    creditor_name: str = Field(min_length=1)
    amount_minor: int = Field(strict=True, gt=0)
    currency: str = Field(min_length=3, max_length=3)
    due_date: date
    invoice_reference: str = Field(min_length=1)
    extraction_mode: ExtractionMode
    evidence: list[EvidenceReference] = Field(min_length=1)

    @field_validator("currency")
    @classmethod
    def validate_payment_currency(cls, value: str) -> str:
        """Reject currencies outside the supported payment allowlist."""

        if not is_supported_payment_currency(value):
            raise ValueError(
                "Currency is not supported for Cosigner payments."
            )
        return value
