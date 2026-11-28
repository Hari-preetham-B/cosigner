"""
Initial deterministic policy decision engine.

The policy engine evaluates validation and sender authentication.
Extraction success alone never authorises payment.
"""

from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)


def decide_policy(
    validation_outcome: ValidationOutcome,
    sender_auth_level: SenderAuthLevel,
) -> PolicyDecision:
    """
    Return the most restrictive applicable policy decision.

    G1 baseline:
    - Invalid bills are blocked.
    - Bills requiring review remain in review.
    - Unauthenticated senders require human review.
    - Authenticated, valid bills may proceed to the approval workflow.

    PROCEED does not mean payment is authorised or executed.
    """

    if validation_outcome == ValidationOutcome.INVALID:
        return PolicyDecision.BLOCK

    if validation_outcome == ValidationOutcome.REVIEW_REQUIRED:
        return PolicyDecision.REVIEW_REQUIRED

    if validation_outcome != ValidationOutcome.VALID:
        return PolicyDecision.REVIEW_REQUIRED

    if sender_auth_level == SenderAuthLevel.UNAUTHENTICATED:
        return PolicyDecision.REVIEW_REQUIRED

    if sender_auth_level not in {
        SenderAuthLevel.E1_PINNED_DKIM,
        SenderAuthLevel.E2_CHANNEL_ATTESTED,
    }:
        return PolicyDecision.REVIEW_REQUIRED

    return PolicyDecision.PROCEED