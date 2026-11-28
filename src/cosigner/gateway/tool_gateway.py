"""Single controlled gateway for synthetic payment side effects."""

import json
import uuid
from pathlib import Path

from cosigner.approvals.approval_store import (
    ApprovalError,
    consume_approval_and_mark_sending,
    issue_approval_token,
)
from cosigner.effects.effect_ledger import (
    EffectState,
    create_effect,
    get_effect,
    list_effects,
    transition_effect,
)
from cosigner.ledger.payee_ledger import (
    find_trusted_payee,
    get_trusted_payee,
    normalize_creditor_name,
)
from cosigner.models import (
    Bill,
    ItemState,
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.payments.client import (
    PaymentClient,
    PaymentNotFound,
    PaymentOutcomeUnknown,
    PaymentProviderError,
)
from cosigner.safety.kill_switch import (
    KillSwitchError,
    get_kill_switch_status,
)
from cosigner.sandbox.payment_sandbox import PROVIDER_NAME
from cosigner.storage.database import get_item


class GatewayError(RuntimeError):
    """A payment request failed a gateway safety check."""


class ToolGateway:
    """Enforce policy, trusted destinations and human approval for payments."""

    def __init__(
        self,
        db_path: str | Path,
        payment_client: PaymentClient,
    ) -> None:
        self.db_path = Path(db_path)
        self.payment_client = payment_client

    def _load_context(self, item_id: str):
        item = get_item(self.db_path, item_id)

        if item is None:
            raise GatewayError("Bill item does not exist.")

        if item["state"] != ItemState.READY.value:
            raise GatewayError("Bill item is not in READY state.")

        if item["validation_outcome"] != ValidationOutcome.VALID.value:
            raise GatewayError("Bill has not passed deterministic validation.")

        if item["policy_decision"] != PolicyDecision.PROCEED.value:
            raise GatewayError("Policy does not permit payment preparation.")

        if item["sender_auth_level"] not in {
            SenderAuthLevel.E1_PINNED_DKIM.value,
            SenderAuthLevel.E2_CHANNEL_ATTESTED.value,
        }:
            raise GatewayError("Sender authentication is insufficient.")

        try:
            bill = Bill.model_validate({
                "item_id": item["item_id"],
                "source_id": item["source_id"],
                "creditor_name": item["creditor_name"],
                "amount_minor": item["amount_minor"],
                "currency": item["currency"],
                "due_date": item["due_date"],
                "invoice_reference": item["invoice_reference"],
                "extraction_mode": item["extraction_mode"],
                "evidence": json.loads(item["evidence_json"]),
            })
        except (ValueError, TypeError, KeyError) as exc:
            raise GatewayError("Persisted bill data is invalid.") from exc

        try:
            payee = find_trusted_payee(
                self.db_path,
                bill.creditor_name,
                bill.currency,
            )
        except ValueError as exc:
            raise GatewayError("Trusted payee resolution is ambiguous.") from exc

        if payee is None:
            raise GatewayError("No active trusted payee matches this bill.")

        return item, bill, payee

    @staticmethod
    def _preview(effect: dict, bill: Bill) -> dict:
        """Return payment details without exposing destination credentials."""

        return {
            "effect_id": effect["effect_id"],
            "item_id": effect["item_id"],
            "payee_id": effect["payee_id"],
            "payee_version": effect["payee_version"],
            "creditor_name": bill.creditor_name,
            "amount_minor": bill.amount_minor,
            "currency": bill.currency,
            "due_date": bill.due_date.isoformat(),
            "reference": bill.invoice_reference,
            "state": effect["state"],
        }

    def prepare_payment(self, item_id: str) -> dict:
        """Create a durable payment intent. Does not submit a payment."""

        try:
            kill_switch = get_kill_switch_status(self.db_path)
        except KillSwitchError as exc:
            raise GatewayError(
                "Payment preparation blocked because kill-switch state "
                "is unavailable."
            ) from exc

        if kill_switch["state"] != "RUNNING":
            raise GatewayError(
                "Payment preparation is blocked while the kill switch is HALTED."
            )

        _, bill, payee = self._load_context(item_id)

        existing = list_effects(self.db_path, item_id=item_id)
        blocking_states = {
            EffectState.INTENT.value,
            EffectState.SENDING.value,
            EffectState.UNKNOWN.value,
            EffectState.SUCCEEDED.value,
        }

        if any(effect["state"] in blocking_states for effect in existing):
            raise GatewayError(
                "An active or completed payment effect already exists for this item."
            )

        effect = create_effect(
            self.db_path,
            item_id=bill.item_id,
            payee_id=payee.payee_id,
            payee_version=payee.version,
            amount_minor=bill.amount_minor,
            currency=bill.currency,
            reference=bill.invoice_reference,
            idempotency_key=uuid.uuid4().hex,
        )

        return self._preview(effect, bill)

    def issue_approval(self, effect_id: str) -> dict:
        """Issue a one-time token for an explicitly approved payment intent.

        The authenticated human-facing interface must call this method only
        after receiving an explicit approval action from the owner.
        """

        effect = get_effect(self.db_path, effect_id)

        if effect is None:
            raise GatewayError("Payment effect does not exist.")

        if effect["state"] != EffectState.INTENT.value:
            raise GatewayError("Only an INTENT effect can receive approval.")

        _, bill, payee = self._load_context(effect["item_id"])

        self._validate_effect(effect, bill, payee)

        return issue_approval_token(self.db_path, effect_id)

    @staticmethod
    def _validate_effect(effect: dict, bill: Bill, payee) -> None:
        if effect["item_id"] != bill.item_id:
            raise GatewayError("Payment effect item does not match the bill.")

        if effect["payee_id"] != payee.payee_id:
            raise GatewayError("Payment effect destination does not match the ledger.")

        if effect["payee_version"] != payee.version:
            raise GatewayError("Trusted payee changed after payment preparation.")

        if not payee.active:
            raise GatewayError("Trusted payee is inactive.")

        if (
            effect["amount_minor"] != bill.amount_minor
            or effect["currency"] != bill.currency
            or effect["reference"] != bill.invoice_reference
        ):
            raise GatewayError("Payment effect details do not match the persisted bill.")

        if normalize_creditor_name(payee.creditor_name) != normalize_creditor_name(
            bill.creditor_name
        ):
            raise GatewayError("Bill creditor does not match the trusted payee.")

    def reconcile_unknown_payment(self, effect_id: str) -> dict:
        """Resolve an UNKNOWN effect without ever resubmitting the payment."""

        effect = get_effect(self.db_path, effect_id)

        if effect is None:
            raise GatewayError("Payment effect does not exist.")

        if effect["state"] != EffectState.UNKNOWN.value:
            raise GatewayError("Only UNKNOWN payment effects can be reconciled.")

        try:
            result = self.payment_client.get_payment_by_idempotency_key(
                effect["idempotency_key"]
            )
        except PaymentNotFound:
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.UNKNOWN,
                new_state=EffectState.FAILED,
                error_code="RECONCILED_ABSENT",
            )
        except (PaymentOutcomeUnknown, PaymentProviderError):
            # A failed or ambiguous lookup is not evidence that no payment exists.
            return get_effect(self.db_path, effect_id)

        if (
            result.provider != PROVIDER_NAME
            or result.status != "SUCCEEDED"
            or result.payee_id != effect["payee_id"]
            or result.amount_minor != effect["amount_minor"]
            or result.currency != effect["currency"]
            or result.reference != effect["reference"]
        ):
            # Do not resolve a mismatched provider record. Human investigation
            # is required before this effect can leave UNKNOWN.
            return get_effect(self.db_path, effect_id)

        return transition_effect(
            self.db_path,
            effect_id,
            expected_state=EffectState.UNKNOWN,
            new_state=EffectState.SUCCEEDED,
            provider_payment_id=result.payment_id,
        )

    def submit_approved_payment(self, effect_id: str, token: str) -> dict:
        """Consume approval, submit once, and persist the provider outcome."""

        effect = get_effect(self.db_path, effect_id)

        if effect is None:
            raise GatewayError("Payment effect does not exist.")

        if effect["state"] != EffectState.INTENT.value:
            raise GatewayError("Payment effect is not awaiting approval.")

        _, bill, payee = self._load_context(effect["item_id"])
        self._validate_effect(effect, bill, payee)

        try:
            sending_effect = consume_approval_and_mark_sending(
                self.db_path,
                effect_id,
                token,
            )
        except ApprovalError:
            raise

        # Recheck the persisted item and payee after the atomic approval
        # transition, but before any provider request is made.
        try:
            _, bill, payee = self._load_context(effect["item_id"])
            self._validate_effect(sending_effect, bill, payee)
            current_payee = get_trusted_payee(
                self.db_path,
                sending_effect["payee_id"],
            )

            if (
                current_payee is None
                or not current_payee.active
                or current_payee.version != sending_effect["payee_version"]
            ):
                raise GatewayError("Trusted payee changed before submission.")

        except GatewayError:
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.FAILED,
                error_code="PRE_SUBMISSION_VALIDATION_FAILED",
            )

        try:
            result = self.payment_client.submit(
                bill,
                current_payee,
                sending_effect["idempotency_key"],
            )

        except PaymentOutcomeUnknown:
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.UNKNOWN,
                error_code="OUTCOME_UNKNOWN",
            )

        except PaymentProviderError:
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.FAILED,
                error_code="PROVIDER_REJECTED",
            )

        except ValueError:
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.FAILED,
                error_code="CLIENT_VALIDATION_FAILED",
            )

        except Exception:
            # An unexpected failure may have occurred after dispatch.
            # Conservatively record UNKNOWN and never retry automatically.
            transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.UNKNOWN,
                error_code="UNEXPECTED_SUBMISSION_ERROR",
            )
            raise

        if (
            result.status != "SUCCEEDED"
            or result.provider != PROVIDER_NAME
        ):
            return transition_effect(
                self.db_path,
                effect_id,
                expected_state=EffectState.SENDING,
                new_state=EffectState.UNKNOWN,
                error_code="UNVERIFIED_PROVIDER_RESPONSE",
            )

        return transition_effect(
            self.db_path,
            effect_id,
            expected_state=EffectState.SENDING,
            new_state=EffectState.SUCCEEDED,
            provider_payment_id=result.payment_id,
        )
