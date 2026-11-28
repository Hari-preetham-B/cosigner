"""Tests for the controlled payment gateway."""

from datetime import date

import httpx
import pytest

from cosigner.approvals.approval_store import ApprovalError
from cosigner.effects.effect_ledger import EffectState, get_effect
from cosigner.gateway.tool_gateway import GatewayError, ToolGateway
from cosigner.ledger.payee_ledger import add_trusted_payee
from cosigner.models import (
    Bill,
    EvidenceReference,
    ExtractionMode,
    ItemState,
    PolicyDecision,
    SenderAuthLevel,
    SourceSegment,
    ValidationOutcome,
)
from cosigner.models_payee import TrustedPayee
from cosigner.payments.client import PaymentClient
from cosigner.safety.kill_switch import halt
from cosigner.storage.database import initialize_database, save_item


def setup_gateway(tmp_path, auth=SenderAuthLevel.E1_PINNED_DKIM):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = Bill(
        item_id="ITEM-GATEWAY-001",
        source_id="SOURCE-001",
        creditor_name="Example Utilities",
        amount_minor=125000,
        currency="INR",
        due_date=date(2026, 12, 15),
        invoice_reference="INV-GATEWAY-001",
        extraction_mode=ExtractionMode.RULES_ONLY,
        evidence=[
            EvidenceReference(
                field_name="creditor_name",
                extracted_value="Example Utilities",
                source_text="Example Utilities",
                source_segment=SourceSegment.BODY_VISIBLE,
                extractor_identity="G1_STUB_EXTRACTOR",
                deterministic_value="Example Utilities",
            )
        ],
    )

    save_item(
        db_path,
        bill,
        ValidationOutcome.VALID,
        PolicyDecision.PROCEED,
        auth,
    )

    payee = TrustedPayee(
        payee_id="PAYEE-GATEWAY-001",
        creditor_name="Example Utilities",
        currency="INR",
        beneficiary_name="Example Utilities Pvt Ltd",
        account_identifier="SYNTHETIC-ACCOUNT-123",
        active=True,
        version=1,
    )
    add_trusted_payee(db_path, payee)

    calls = []

    def handler(request):
        calls.append(request)
        return httpx.Response(
            200,
            json={
                "payment_id": "SIM-GATEWAY-001",
                "payee_id": payee.payee_id,
                "amount_minor": bill.amount_minor,
                "currency": bill.currency,
                "reference": bill.invoice_reference,
                "status": "SUCCEEDED",
                "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
                "created_at": "2026-11-28T10:00:00+00:00",
            },
        )

    client = PaymentClient(transport=httpx.MockTransport(handler))
    gateway = ToolGateway(db_path, client)

    return db_path, gateway, calls, bill, payee


def test_prepare_payment_creates_intent_without_exposing_account(tmp_path):
    _, gateway, calls, _, payee = setup_gateway(tmp_path)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")

    assert preview["state"] == EffectState.INTENT.value
    assert preview["payee_id"] == payee.payee_id
    assert preview["amount_minor"] == 125000
    assert "account_identifier" not in preview
    assert "beneficiary_name" not in preview
    assert calls == []


def test_halted_kill_switch_blocks_payment_preparation(tmp_path):
    db_path, gateway, calls, _, _ = setup_gateway(tmp_path)

    halt(db_path, "Emergency stop")

    with pytest.raises(GatewayError, match="HALTED"):
        gateway.prepare_payment("ITEM-GATEWAY-001")

    assert calls == []


def test_missing_kill_switch_state_blocks_payment_preparation(tmp_path):
    db_path, gateway, calls, _, _ = setup_gateway(tmp_path)

    from cosigner.storage.database import get_connection

    with get_connection(db_path) as connection:
        connection.execute(
            "DELETE FROM kill_switch WHERE singleton_id = 1"
        )

    with pytest.raises(GatewayError, match="unavailable"):
        gateway.prepare_payment("ITEM-GATEWAY-001")

    assert calls == []


def test_unauthenticated_item_cannot_prepare_payment(tmp_path):
    _, gateway, calls, _, _ = setup_gateway(
        tmp_path,
        auth=SenderAuthLevel.UNAUTHENTICATED,
    )

    with pytest.raises(GatewayError, match="authentication"):
        gateway.prepare_payment("ITEM-GATEWAY-001")

    assert calls == []


def test_missing_trusted_payee_cannot_prepare_payment(tmp_path):
    db_path, gateway, calls, _, _ = setup_gateway(tmp_path)

    from cosigner.storage.database import get_connection

    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM trusted_payees")

    with pytest.raises(GatewayError, match="No active trusted payee"):
        gateway.prepare_payment("ITEM-GATEWAY-001")

    assert calls == []


def test_successful_payment_uses_only_ledger_destination(tmp_path):
    db_path, gateway, calls, _, payee = setup_gateway(tmp_path)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])

    result = gateway.submit_approved_payment(
        preview["effect_id"],
        approval["token"],
    )

    assert result["state"] == EffectState.SUCCEEDED.value
    assert result["provider_payment_id"] == "SIM-GATEWAY-001"
    assert len(calls) == 1

    request_payload = __import__("json").loads(calls[0].content)

    assert request_payload["payee_id"] == payee.payee_id
    assert request_payload["beneficiary_name"] == payee.beneficiary_name
    assert request_payload["account_identifier"] == payee.account_identifier
    assert request_payload["amount_minor"] == 125000

    persisted = get_effect(db_path, preview["effect_id"])
    assert persisted["state"] == EffectState.SUCCEEDED.value


def test_approval_token_cannot_submit_twice(tmp_path):
    _, gateway, calls, _, _ = setup_gateway(tmp_path)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])

    gateway.submit_approved_payment(preview["effect_id"], approval["token"])

    with pytest.raises(GatewayError, match="not awaiting approval"):
        gateway.submit_approved_payment(preview["effect_id"], approval["token"])

    assert len(calls) == 1


def test_invalid_approval_does_not_call_provider(tmp_path):
    _, gateway, calls, _, _ = setup_gateway(tmp_path)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")

    with pytest.raises(ApprovalError):
        gateway.submit_approved_payment(
            preview["effect_id"],
            "invalid-approval-token",
        )

    assert calls == []


def test_uncertain_provider_outcome_is_recorded_as_unknown(tmp_path):
    db_path, _, _, _, _ = setup_gateway(tmp_path)

    def timeout_handler(request):
        raise httpx.ReadTimeout("Simulated timeout")

    client = PaymentClient(transport=httpx.MockTransport(timeout_handler))
    gateway = ToolGateway(db_path, client)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])

    result = gateway.submit_approved_payment(
        preview["effect_id"],
        approval["token"],
    )

    assert result["state"] == EffectState.UNKNOWN.value
    assert result["error_code"] == "OUTCOME_UNKNOWN"


def test_provider_rejection_is_recorded_as_failed(tmp_path):
    db_path, _, _, _, _ = setup_gateway(tmp_path)

    def rejection_handler(request):
        return httpx.Response(400, json={"detail": "Rejected"})

    client = PaymentClient(transport=httpx.MockTransport(rejection_handler))
    gateway = ToolGateway(db_path, client)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])

    result = gateway.submit_approved_payment(
        preview["effect_id"],
        approval["token"],
    )

    assert result["state"] == EffectState.FAILED.value
    assert result["error_code"] == "PROVIDER_REJECTED"


def test_duplicate_payment_intent_for_same_item_is_blocked(tmp_path):
    _, gateway, calls, _, _ = setup_gateway(tmp_path)

    gateway.prepare_payment("ITEM-GATEWAY-001")

    with pytest.raises(GatewayError, match="already exists"):
        gateway.prepare_payment("ITEM-GATEWAY-001")

    assert calls == []


def test_unknown_item_cannot_prepare_payment(tmp_path):
    _, gateway, calls, _, _ = setup_gateway(tmp_path)

    with pytest.raises(GatewayError, match="does not exist"):
        gateway.prepare_payment("ITEM-MISSING")

    assert calls == []


def make_unknown_effect(tmp_path):
    db_path, _, _, _, _ = setup_gateway(tmp_path)

    def timeout_handler(request):
        raise httpx.ReadTimeout("Simulated response loss")

    submitting_client = PaymentClient(
        transport=httpx.MockTransport(timeout_handler)
    )
    gateway = ToolGateway(db_path, submitting_client)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])
    unknown = gateway.submit_approved_payment(
        preview["effect_id"],
        approval["token"],
    )

    assert unknown["state"] == EffectState.UNKNOWN.value
    return db_path, preview, unknown


def reconciliation_response():
    return {
        "payment_id": "SIM-RECONCILED-001",
        "payee_id": "PAYEE-GATEWAY-001",
        "amount_minor": 125000,
        "currency": "INR",
        "reference": "INV-GATEWAY-001",
        "status": "SUCCEEDED",
        "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
        "created_at": "2026-11-28T10:00:00+00:00",
    }


def test_reconciliation_finds_successful_payment(tmp_path):
    db_path, preview, _ = make_unknown_effect(tmp_path)

    client = PaymentClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=reconciliation_response())
        )
    )
    gateway = ToolGateway(db_path, client)

    result = gateway.reconcile_unknown_payment(preview["effect_id"])

    assert result["state"] == EffectState.SUCCEEDED.value
    assert result["provider_payment_id"] == "SIM-RECONCILED-001"


def test_reconciliation_marks_authoritatively_absent_payment_failed(tmp_path):
    db_path, preview, _ = make_unknown_effect(tmp_path)

    client = PaymentClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(404, json={"detail": "Not found"})
        )
    )
    gateway = ToolGateway(db_path, client)

    result = gateway.reconcile_unknown_payment(preview["effect_id"])

    assert result["state"] == EffectState.FAILED.value
    assert result["error_code"] == "RECONCILED_ABSENT"


def test_reconciliation_timeout_leaves_effect_unknown(tmp_path):
    db_path, preview, _ = make_unknown_effect(tmp_path)

    def timeout_handler(request):
        raise httpx.ReadTimeout("Lookup timed out")

    client = PaymentClient(
        transport=httpx.MockTransport(timeout_handler)
    )
    gateway = ToolGateway(db_path, client)

    result = gateway.reconcile_unknown_payment(preview["effect_id"])

    assert result["state"] == EffectState.UNKNOWN.value


def test_reconciliation_mismatch_leaves_effect_unknown(tmp_path):
    db_path, preview, _ = make_unknown_effect(tmp_path)
    payload = reconciliation_response()
    payload["amount_minor"] += 1

    client = PaymentClient(
        transport=httpx.MockTransport(
            lambda request: httpx.Response(200, json=payload)
        )
    )
    gateway = ToolGateway(db_path, client)

    result = gateway.reconcile_unknown_payment(preview["effect_id"])

    assert result["state"] == EffectState.UNKNOWN.value
    assert result["provider_payment_id"] is None


def test_reconciliation_rejects_non_unknown_effect(tmp_path):
    db_path, gateway, _, _, _ = setup_gateway(tmp_path)
    preview = gateway.prepare_payment("ITEM-GATEWAY-001")

    with pytest.raises(GatewayError, match="Only UNKNOWN"):
        gateway.reconcile_unknown_payment(preview["effect_id"])



def test_successful_payment_lifecycle_has_complete_verified_audit_chain(
    tmp_path,
):
    import sqlite3

    from cosigner.storage.audit import verify_audit_chain

    db_path, gateway, calls, _, _ = setup_gateway(tmp_path)

    preview = gateway.prepare_payment("ITEM-GATEWAY-001")
    approval = gateway.issue_approval(preview["effect_id"])
    result = gateway.submit_approved_payment(
        preview["effect_id"],
        approval["token"],
    )

    assert result["state"] == EffectState.SUCCEEDED.value
    assert len(calls) == 1

    verification = verify_audit_chain(db_path)
    assert verification["valid"] is True

    connection = sqlite3.connect(db_path)
    try:
        events = connection.execute(
            "SELECT sequence, event_type FROM audit_events ORDER BY sequence"
        ).fetchall()
    finally:
        connection.close()

    expected_events = [
        "ITEM_CREATED",
        "PAYEE_ADDED",
        "EFFECT_CREATED",
        "APPROVAL_ISSUED",
        "APPROVAL_CONSUMED",
        "EFFECT_STATE_CHANGED",
        "EFFECT_STATE_CHANGED",
    ]

    assert [event_type for _, event_type in events] == expected_events
    assert [sequence for sequence, _ in events] == list(
        range(1, len(expected_events) + 1)
    )
    assert verification["event_count"] == len(expected_events)
    assert len(verification["head_hash"]) == 64
