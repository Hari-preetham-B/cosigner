"""
Cosigner foundational data models.

These models define the validated contracts used by
the bill ingestion and processing pipeline.
"""

from dataclasses import dataclass
from datetime import date, datetime
from enum import StrEnum
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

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


@dataclass(frozen=True)
class SourceSnapshot:
    """Immutable captured source representation."""

    source_id: str
    content_sha256: str
    content: bytes
    original_path: Path


class SourceEvidence(CosignerBaseModel):
    """Generalized evidence reference for multi-format and multi-source inputs."""

    field_name: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    segment_id: str = Field(min_length=1)
    source_segment: SourceSegment
    evidence_text: str = Field(min_length=1)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    extractor_identity: str = Field(min_length=1)
    deterministic_value: Any | None = None

    @model_validator(mode="after")
    def validate_offsets(self) -> "SourceEvidence":
        if (self.start_offset is None) != (self.end_offset is None):
            raise ValueError("start_offset and end_offset must either both be present or both absent.")
        if self.start_offset is not None and self.end_offset is not None:
            if self.start_offset > self.end_offset:
                raise ValueError("start_offset must not exceed end_offset.")
        return self


class SourceAssessmentResult(CosignerBaseModel):
    """Outcome of assessing any input source (bill or non-bill)."""

    source_id: str = Field(min_length=1)
    content_sha256: str = Field(min_length=64, max_length=64)
    parse_status: Literal["PARSED", "FAILED", "UNSUPPORTED"]
    assessment_status: Literal["ACCEPTED", "REVIEW_REQUIRED", "REJECTED"]
    reason_codes: list[str] = Field(default_factory=list)
    candidate_data: dict[str, Any] | None = None
    extraction_mode: ExtractionMode
    extractor_identity: str | None = None
    validation_outcome: ValidationOutcome | None = None
    policy_decision: PolicyDecision | None = None
    policy_reason_codes: list[str] = Field(default_factory=list)
    sender_auth_level: SenderAuthLevel | None = None
    item_id: str | None = None


class NonPaymentEffectState(StrEnum):
    PENDING = "PENDING"
    DISPATCHING = "DISPATCHING"
    SUCCEEDED = "SUCCEEDED"
    FAILED = "FAILED"
    UNCERTAIN = "UNCERTAIN"


class NonPaymentEffectType(StrEnum):
    CALENDAR_REMINDER_CREATE = "CALENDAR_REMINDER_CREATE"
    DIGEST_WRITE = "DIGEST_WRITE"


class NonPaymentEffect(CosignerBaseModel):
    """Durable record of an authorized non-payment external effect."""

    effect_id: str = Field(min_length=1)
    effect_type: NonPaymentEffectType
    source_id: str = Field(min_length=1)
    content_sha256: str = Field(min_length=64, max_length=64)
    idempotency_key: str = Field(min_length=1)
    payload: dict[str, Any]
    payload_hash: str = Field(min_length=64, max_length=64)
    state: NonPaymentEffectState
    created_at: str = Field(min_length=1)
    updated_at: str = Field(min_length=1)
    result: dict[str, Any] | None = None
    error: dict[str, Any] | None = None
    attempt_count: int = Field(default=0, ge=0)
    attempt_id: str | None = None
    dispatch_started_at: str | None = None
    authorization_id: str | None = None


class CalendarReminder(CosignerBaseModel):
    """Normalized calendar reminder specification."""

    uid: str = Field(min_length=1)
    title: str = Field(min_length=1)
    description: str = Field(default="")
    start_at: datetime
    end_at: datetime
    timezone: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    reminder_id: str = Field(min_length=1)
    authorization_id: str = Field(min_length=1)
    contributing_source_ids: list[str] = Field(default_factory=list)
    reminder_business_key: str = Field(min_length=64, max_length=64)

    @field_validator("start_at", "end_at")
    @classmethod
    def validate_whole_seconds_and_tz(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("Reminder datetimes must be timezone-aware.")
        if value.microsecond != 0:
            raise ValueError("Reminder datetimes must have whole-second precision (microsecond must be 0).")
        return value


class OwnerDigest(CosignerBaseModel):
    """Structured operational digest report for owner review."""

    digest_id: str = Field(min_length=1)
    generated_at: str = Field(min_length=1)
    completed_items: list[dict[str, Any]] = Field(default_factory=list)
    pending_reviews: list[dict[str, Any]] = Field(default_factory=list)
    failed_operations: list[dict[str, Any]] = Field(default_factory=list)
    pending_payment_intents: list[dict[str, Any]] = Field(default_factory=list)
    authorization_id: str = Field(min_length=1)


class LoopConfig(CosignerBaseModel):
    """Configuration for autonomous loop execution."""

    inbox_path: Path
    max_items_per_run: int = Field(default=50, gt=0)
    max_errors_per_run: int = Field(default=10, ge=0)
    max_llm_calls_per_run: int = Field(default=20, ge=0)
    watch_mode: bool = False
    poll_interval_seconds: float = Field(default=2.0, gt=0)


class LoopItemResult(CosignerBaseModel):
    """Per-item outcome within an autonomous loop run."""

    source_id: str = Field(min_length=1)
    content_hash: str = Field(min_length=64, max_length=64)
    status: str = Field(min_length=1)
    reason_codes: list[str] = Field(default_factory=list)
    assessment_id: str | None = None
    effects_created: list[str] = Field(default_factory=list)

    @property
    def content_sha256(self) -> str:
        return self.content_hash


class LoopRunResult(CosignerBaseModel):
    """Aggregated outcome of an autonomous loop run."""

    run_id: str = Field(min_length=1)
    status: str = Field(min_length=1)
    discovered: int = Field(default=0, ge=0)
    processed: int = Field(default=0, ge=0)
    skipped: int = Field(default=0, ge=0)
    failed: int = Field(default=0, ge=0)
    review_required: int = Field(default=0, ge=0)
    effects_created: int = Field(default=0, ge=0)
    stop_reason: str | None = None
    item_results: list[LoopItemResult] = Field(default_factory=list)

