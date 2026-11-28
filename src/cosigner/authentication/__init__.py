"""Owner-controlled sender authentication."""

from cosigner.authentication.pinned_dkim import (
    DkimVerificationResult,
    verify_pinned_dkim,
)

__all__ = ["DkimVerificationResult", "verify_pinned_dkim"]
