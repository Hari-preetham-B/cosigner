"""
G1 end-to-end bill processing pipeline.

Email -> Extraction -> Validation -> Policy -> SQLite

No external side effects or payments are performed here.
"""

from dataclasses import dataclass
from pathlib import Path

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


def process_email(
    email_path: str | Path,
    db_path: str | Path,
    sender_auth_level: SenderAuthLevel = SenderAuthLevel.UNAUTHENTICATED,
) -> ProcessingResult:
    """
    Process one email and persist its bill record.

    Sender authentication defaults to UNAUTHENTICATED.
    The caller must supply authentication evidence from a trusted
    authentication component before a higher level can be used.
    """

    email = read_eml(email_path)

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
    )

    return ProcessingResult(
        bill=bill,
        validation_outcome=validation_outcome,
        policy_decision=policy_decision,
        sender_auth_level=sender_auth_level,
    )