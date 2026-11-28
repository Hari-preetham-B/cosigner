"""
Bill processing pipeline.

Email -> Pinned DKIM verification -> Extraction -> Validation -> Policy -> SQLite

This pipeline performs no external side effects or payments.
"""

from dataclasses import dataclass
from pathlib import Path

from cosigner.authentication.pinned_dkim import (
    DkimVerificationResult,
    verify_pinned_dkim,
)
from cosigner.extraction.stub_extractor import extract_bill_stub
from cosigner.ingestion.email_reader import read_eml
from cosigner.models import (
    Bill,
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.policy.decision_engine import decide_policy
from cosigner.storage.database import initialize_database, save_item
from cosigner.validation.bill_validator import validate_bill


@dataclass(frozen=True)
class ProcessingResult:
    """Result of processing one email."""

    bill: Bill
    validation_outcome: ValidationOutcome
    policy_decision: PolicyDecision
    sender_auth_level: SenderAuthLevel
    auth_evidence: DkimVerificationResult


def process_email(
    email_path: str | Path,
    db_path: str | Path,
) -> ProcessingResult:
    """
    Process and persist one email.

    E1 is assigned only after successful verification against an
    owner-pinned DKIM key. E2 is not available through .eml ingestion.
    """

    email = read_eml(email_path)
    auth_evidence = verify_pinned_dkim(email_path)

    sender_auth_level = (
        SenderAuthLevel.E1_PINNED_DKIM
        if auth_evidence.authenticated
        else SenderAuthLevel.UNAUTHENTICATED
    )

    bill = extract_bill_stub(email)
    validation_outcome = validate_bill(bill, email)

    policy_decision = decide_policy(
        validation_outcome,
        sender_auth_level,
    )

    initialize_database(db_path)

    save_item(
        db_path=db_path,
        bill=bill,
        validation_outcome=validation_outcome,
        policy_decision=policy_decision,
        sender_auth_level=sender_auth_level,
        auth_evidence={
            "authenticated": auth_evidence.authenticated,
            "domain": auth_evidence.domain,
            "selector": auth_evidence.selector,
            "reason": auth_evidence.reason,
            "message_sha256": auth_evidence.message_sha256,
        },
    )

    return ProcessingResult(
        bill=bill,
        validation_outcome=validation_outcome,
        policy_decision=policy_decision,
        sender_auth_level=sender_auth_level,
        auth_evidence=auth_evidence,
    )
