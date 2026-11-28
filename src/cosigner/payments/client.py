"""HTTP client for the local synthetic payment provider."""

from typing import Any

import httpx

from cosigner.ledger.payee_ledger import normalize_creditor_name
from cosigner.models import Bill
from cosigner.models_payee import TrustedPayee
from cosigner.sandbox.payment_sandbox import SandboxPaymentResponse


class PaymentProviderError(RuntimeError):
    """A definite payment-provider rejection or response error."""


class PaymentOutcomeUnknown(RuntimeError):
    """The provider may have processed a submission, but confirmation is absent."""


class PaymentNotFound(PaymentProviderError):
    """The sandbox authoritatively has no payment for an idempotency key."""


class PaymentClient:
    """Synchronous client for the local synthetic payment sandbox."""

    def __init__(
        self,
        base_url: str = "http://127.0.0.1:8765",
        timeout: float = 5.0,
        transport: Any = None,
    ) -> None:
        if timeout <= 0:
            raise ValueError("Payment client timeout must be positive.")

        self._client = httpx.Client(
            base_url=base_url.rstrip("/"),
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        """Close the underlying HTTP connection pool."""

        self._client.close()

    def __enter__(self) -> "PaymentClient":
        return self

    def __exit__(self, exc_type, exc_value, traceback) -> None:
        self.close()

    @staticmethod
    def _validate_payment(
        bill: Bill,
        payee: TrustedPayee,
        idempotency_key: str,
    ) -> None:
        if not payee.active:
            raise ValueError("Inactive trusted payees cannot receive payments.")

        if (
            normalize_creditor_name(bill.creditor_name)
            != normalize_creditor_name(payee.creditor_name)
        ):
            raise ValueError("Bill creditor does not match the trusted payee.")

        if bill.currency != payee.currency:
            raise ValueError("Bill currency does not match the trusted payee.")

        if (
            not isinstance(idempotency_key, str)
            or not 16 <= len(idempotency_key) <= 128
            or not idempotency_key.strip()
        ):
            raise ValueError("Idempotency key must contain 16 to 128 characters.")

    def submit(
        self,
        bill: Bill,
        payee: TrustedPayee,
        idempotency_key: str,
    ) -> SandboxPaymentResponse:
        """Submit a payment using destination details from the trusted payee."""

        self._validate_payment(bill, payee, idempotency_key)

        payload = {
            "payee_id": payee.payee_id,
            "amount_minor": bill.amount_minor,
            "currency": bill.currency,
            "beneficiary_name": payee.beneficiary_name,
            "account_identifier": payee.account_identifier,
            "reference": bill.invoice_reference,
        }

        try:
            response = self._client.post(
                "/payments",
                json=payload,
                headers={"Idempotency-Key": idempotency_key},
            )
        except httpx.TransportError as exc:
            raise PaymentOutcomeUnknown(
                "Payment submission transport failed. Reconcile before retrying."
            ) from exc

        if response.status_code >= 500:
            raise PaymentOutcomeUnknown(
                "Payment provider returned a server error. Reconcile before retrying."
            )

        if response.is_error:
            raise PaymentProviderError(
                f"Payment provider rejected the request: HTTP {response.status_code}."
            )

        try:
            result = SandboxPaymentResponse.model_validate(response.json())
        except (ValueError, TypeError) as exc:
            raise PaymentOutcomeUnknown(
                "Payment provider response could not be verified. Reconcile before retrying."
            ) from exc

        if (
            result.payee_id != payee.payee_id
            or result.amount_minor != bill.amount_minor
            or result.currency != bill.currency
            or result.reference != bill.invoice_reference
        ):
            raise PaymentOutcomeUnknown(
                "Payment provider response does not match the submitted payment."
            )

        return result

    def get_payment_by_idempotency_key(
        self,
        idempotency_key: str,
    ) -> SandboxPaymentResponse:
        """Look up a submitted payment using its durable idempotency key."""

        if (
            not isinstance(idempotency_key, str)
            or not 16 <= len(idempotency_key) <= 128
            or not idempotency_key.strip()
        ):
            raise ValueError("Idempotency key must contain 16 to 128 characters.")

        try:
            response = self._client.get(
                f"/payments/by-idempotency/{idempotency_key}"
            )
        except httpx.TransportError as exc:
            raise PaymentOutcomeUnknown(
                "Payment reconciliation lookup failed. Outcome remains unknown."
            ) from exc

        if response.status_code == 404:
            raise PaymentNotFound(
                "The sandbox has no payment for this idempotency key."
            )

        if response.status_code >= 500:
            raise PaymentOutcomeUnknown(
                "Payment reconciliation provider error. Outcome remains unknown."
            )

        if response.is_error:
            raise PaymentProviderError(
                f"Payment reconciliation failed: HTTP {response.status_code}."
            )

        try:
            return SandboxPaymentResponse.model_validate(response.json())
        except (ValueError, TypeError) as exc:
            raise PaymentOutcomeUnknown(
                "Payment reconciliation response is invalid. Outcome remains unknown."
            ) from exc

    def get_payment(self, payment_id: str) -> SandboxPaymentResponse:
        """Retrieve a payment by provider identifier."""

        if not payment_id or not payment_id.strip():
            raise ValueError("Payment identifier cannot be blank.")

        try:
            response = self._client.get(f"/payments/{payment_id}")
        except httpx.TransportError as exc:
            raise PaymentOutcomeUnknown(
                "Payment status lookup failed. Reconciliation is still required."
            ) from exc

        if response.is_error:
            raise PaymentProviderError(
                f"Payment status lookup failed: HTTP {response.status_code}."
            )

        try:
            return SandboxPaymentResponse.model_validate(response.json())
        except (ValueError, TypeError) as exc:
            raise PaymentProviderError(
                "Payment provider returned an invalid status response."
            ) from exc
