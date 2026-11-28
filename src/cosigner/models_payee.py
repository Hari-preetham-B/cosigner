"""Trusted payee ledger data contracts."""

from pydantic import Field, field_validator

from cosigner.currency import is_supported_payment_currency
from cosigner.models import CosignerBaseModel


class TrustedPayee(CosignerBaseModel):
    """Owner-approved payment destination for a creditor."""

    payee_id: str = Field(min_length=1, pattern=r"^[A-Za-z0-9_-]+$")
    creditor_name: str = Field(min_length=1)
    currency: str = Field(min_length=3, max_length=3)
    beneficiary_name: str = Field(min_length=1)
    account_identifier: str = Field(min_length=1)
    active: bool = Field(strict=True)
    version: int = Field(strict=True, ge=1)

    @field_validator("creditor_name")
    @classmethod
    def validate_creditor_name(cls, value: str) -> str:
        """Reject creditor names containing only whitespace."""

        if not value.strip():
            raise ValueError("Creditor name cannot be blank.")
        return value

    @field_validator("beneficiary_name", "account_identifier")
    @classmethod
    def validate_nonblank_payment_details(cls, value: str) -> str:
        """Reject payment destination fields containing only whitespace."""

        if not value.strip():
            raise ValueError("Payment destination details cannot be blank.")
        return value

    @field_validator("currency")
    @classmethod
    def validate_payment_currency(cls, value: str) -> str:
        """Reject currencies outside the supported payment allowlist."""

        if not is_supported_payment_currency(value):
            raise ValueError(
                "Currency is not supported for Cosigner payments."
            )
        return value
