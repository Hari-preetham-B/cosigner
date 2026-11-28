import pytest

from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.policy.decision_engine import decide_policy


@pytest.mark.parametrize(
    ("validation", "sender_auth", "expected"),
    [
        (
            ValidationOutcome.VALID,
            SenderAuthLevel.E1_PINNED_DKIM,
            PolicyDecision.PROCEED,
        ),
        (
            ValidationOutcome.VALID,
            SenderAuthLevel.E2_CHANNEL_ATTESTED,
            PolicyDecision.PROCEED,
        ),
        (
            ValidationOutcome.VALID,
            SenderAuthLevel.UNAUTHENTICATED,
            PolicyDecision.REVIEW_REQUIRED,
        ),
        (
            ValidationOutcome.INVALID,
            SenderAuthLevel.E1_PINNED_DKIM,
            PolicyDecision.BLOCK,
        ),
        (
            ValidationOutcome.INVALID,
            SenderAuthLevel.UNAUTHENTICATED,
            PolicyDecision.BLOCK,
        ),
        (
            ValidationOutcome.REVIEW_REQUIRED,
            SenderAuthLevel.E1_PINNED_DKIM,
            PolicyDecision.REVIEW_REQUIRED,
        ),
        (
            ValidationOutcome.REVIEW_REQUIRED,
            SenderAuthLevel.UNAUTHENTICATED,
            PolicyDecision.REVIEW_REQUIRED,
        ),
    ],
)
def test_policy_decisions(validation, sender_auth, expected):
    assert decide_policy(validation, sender_auth) == expected


def test_unknown_validation_value_fails_closed():
    assert (
        decide_policy("UNKNOWN", SenderAuthLevel.E1_PINNED_DKIM)
        == PolicyDecision.REVIEW_REQUIRED
    )


def test_unknown_sender_authentication_fails_closed():
    assert (
        decide_policy(ValidationOutcome.VALID, "UNKNOWN")
        == PolicyDecision.REVIEW_REQUIRED
    )