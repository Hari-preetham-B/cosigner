"""Source assessment boundary implementing the generic assess_source contract."""

import os
from pathlib import Path
import tempfile
from typing import Any

from cosigner.extraction.engine import extract_candidate_data
from cosigner.ingestion.adapters import parse_source_snapshot
from cosigner.models import (
    ExtractionMode,
    PolicyDecision,
    SenderAuthLevel,
    SourceAssessmentResult,
    SourceSnapshot,
    ValidationOutcome,
)
from cosigner.pipeline.processor import process_email
from cosigner.storage.audit import append_event
from cosigner.storage.database import get_connection, initialize_database


def assess_source(
    snapshot: SourceSnapshot,
    db_path: str | Path,
    extraction_mode: ExtractionMode = ExtractionMode.RULES_ONLY,
) -> SourceAssessmentResult:
    """Assess any input source snapshot, distinguishing bills from non-bill sources.

    Preserves the existing process_email pipeline for email bills while providing
    a generic assessment boundary for multi-format and non-bill sources.
    """
    path = Path(db_path)
    initialize_database(path)

    # 1. Determine if the source is an email bill eligible for the bill pipeline
    suffix = snapshot.original_path.suffix.lower()
    is_eml = suffix == ".eml"
    is_bill_candidate = False

    if is_eml:
        # Inspect content bytes to see if it matches bill criteria
        content_lower = snapshot.content.lower()
        if b"creditor:" in content_lower and b"amount" in content_lower:
            is_bill_candidate = True

    if is_eml and is_bill_candidate:
        return _assess_email_bill(snapshot, path, extraction_mode)

    # 2. Non-bill source assessment
    return _assess_non_bill_source(snapshot, path, extraction_mode)


def _assess_email_bill(
    snapshot: SourceSnapshot,
    db_path: Path,
    extraction_mode: ExtractionMode,
) -> SourceAssessmentResult:
    """Materialize captured snapshot bytes to a temp file and delegate to process_email."""
    temp_fd, temp_path = tempfile.mkstemp(suffix=".eml")
    try:
        with os.fdopen(temp_fd, "wb") as f:
            f.write(snapshot.content)

        # Delegate directly to existing bill pipeline
        result = process_email(temp_path, db_path)

        # Map validation outcome to assessment status
        if result.validation_outcome == ValidationOutcome.VALID:
            assessment_status = "ACCEPTED"
        elif result.validation_outcome == ValidationOutcome.REVIEW_REQUIRED:
            assessment_status = "REVIEW_REQUIRED"
        else:
            assessment_status = "REJECTED"

        # Explicit deterministic policy reason-code mapping from verified inputs
        policy_reason_codes: list[str] = []
        if result.policy_decision == PolicyDecision.PROCEED:
            policy_reason_codes = []
        elif result.policy_decision == PolicyDecision.REVIEW_REQUIRED:
            if result.validation_outcome == ValidationOutcome.REVIEW_REQUIRED:
                policy_reason_codes.append("VALIDATION_REVIEW_REQUIRED")
            if result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED:
                policy_reason_codes.append("UNAUTHENTICATED_SENDER")
            elif result.sender_auth_level not in {
                SenderAuthLevel.E1_PINNED_DKIM,
                SenderAuthLevel.E2_CHANNEL_ATTESTED,
            }:
                policy_reason_codes.append("UNSUPPORTED_AUTH_LEVEL")
        elif result.policy_decision == PolicyDecision.BLOCK:
            if result.validation_outcome == ValidationOutcome.INVALID:
                policy_reason_codes.append("VALIDATION_INVALID")

        extractor_id = (
            result.bill.evidence[0].extractor_identity
            if result.bill.evidence
            else "G1_STUB_EXTRACTOR"
        )

        assessment = SourceAssessmentResult(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            parse_status="PARSED",
            assessment_status=assessment_status,
            reason_codes=[],
            candidate_data={
                "type": "bill",
                "creditor_name": result.bill.creditor_name,
                "amount_minor": result.bill.amount_minor,
                "currency": result.bill.currency,
                "due_date": result.bill.due_date.isoformat(),
                "invoice_reference": result.bill.invoice_reference,
            },
            extraction_mode=result.bill.extraction_mode,
            extractor_identity=extractor_id,
            validation_outcome=result.validation_outcome,
            policy_decision=result.policy_decision,
            policy_reason_codes=policy_reason_codes,
            sender_auth_level=result.sender_auth_level,
            item_id=result.bill.item_id,
        )

        with get_connection(db_path) as conn:
            append_event(
                conn,
                db_path,
                entity_type="source_assessment",
                entity_id=snapshot.source_id,
                event_type="SOURCE_ASSESSED",
                payload={
                    "assessment_status": assessment.assessment_status,
                    "parse_status": assessment.parse_status,
                    "item_id": assessment.item_id,
                    "policy_decision": assessment.policy_decision.value if assessment.policy_decision else None,
                    "policy_reason_codes": assessment.policy_reason_codes,
                },
            )

        return assessment

    finally:
        try:
            if os.path.exists(temp_path):
                os.remove(temp_path)
        except OSError:
            pass


def _assess_non_bill_source(
    snapshot: SourceSnapshot,
    db_path: Path,
    extraction_mode: ExtractionMode,
) -> SourceAssessmentResult:
    """Parse, extract, and assess any non-bill document or unsupported input."""
    parsed = parse_source_snapshot(snapshot)

    if parsed.parse_status == "UNSUPPORTED":
        assessment = SourceAssessmentResult(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            parse_status="UNSUPPORTED",
            assessment_status="REVIEW_REQUIRED",
            reason_codes=["UNSUPPORTED_TYPE"],
            extraction_mode=extraction_mode,
        )
    elif parsed.parse_status == "FAILED":
        assessment = SourceAssessmentResult(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            parse_status="FAILED",
            assessment_status="REVIEW_REQUIRED",
            reason_codes=["PARSE_FAILED"] + list(parsed.errors),
            extraction_mode=extraction_mode,
        )
    else:
        # Parsed successfully: run extraction & security checks
        candidate_data, evidence, findings = extract_candidate_data(
            parsed,
            mode=extraction_mode,
        )

        if findings:
            assessment_status = "REVIEW_REQUIRED"
            reason_codes = findings
        else:
            assessment_status = "ACCEPTED"
            reason_codes = []

        assessment = SourceAssessmentResult(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            parse_status="PARSED",
            assessment_status=assessment_status,
            reason_codes=reason_codes,
            candidate_data=candidate_data if candidate_data else None,
            extraction_mode=extraction_mode,
            extractor_identity="RULES_EXTRACTOR",
        )

    # Record tamper-evident audit event
    with get_connection(db_path) as conn:
        append_event(
            conn,
            db_path,
            entity_type="source_assessment",
            entity_id=snapshot.source_id,
            event_type="SOURCE_ASSESSED",
            payload={
                "assessment_status": assessment.assessment_status,
                "parse_status": assessment.parse_status,
                "reason_codes": assessment.reason_codes,
                "extraction_mode": assessment.extraction_mode.value,
            },
        )

    return assessment
