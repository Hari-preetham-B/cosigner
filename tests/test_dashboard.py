"""Integration tests for the authenticated Cosigner owner dashboard."""

from datetime import date

import httpx
import pytest
from fastapi.testclient import TestClient

from cosigner.dashboard_app import create_app
from cosigner.dashboard_auth import provision_dashboard_auth
from cosigner.ledger.payee_ledger import add_trusted_payee
from cosigner.models import (
    Bill,
    EvidenceReference,
    ExtractionMode,
    PolicyDecision,
    SenderAuthLevel,
    SourceSegment,
    ValidationOutcome,
)
from cosigner.models_payee import TrustedPayee
from cosigner.payments.client import PaymentClient
from cosigner.storage.database import initialize_database, save_item


@pytest.fixture
def dashboard(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    bill = Bill(
        item_id="ITEM-DASHBOARD-001",
        source_id="SOURCE-DASHBOARD-001",
        creditor_name="Example Utilities",
        amount_minor=125000,
        currency="INR",
        due_date=date(2026, 12, 15),
        invoice_reference="INV-DASHBOARD-001",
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
        SenderAuthLevel.E1_PINNED_DKIM,
    )

    payee = TrustedPayee(
        payee_id="PAYEE-DASHBOARD-001",
        creditor_name="Example Utilities",
        currency="INR",
        beneficiary_name="Example Utilities Pvt Ltd",
        account_identifier="SYNTHETIC-ACCOUNT-DASHBOARD",
        active=True,
        version=1,
    )
    add_trusted_payee(db_path, payee)

    owner_token = provision_dashboard_auth(db_path)
    assert owner_token is not None

    provider_calls = []

    def payment_handler(request):
        provider_calls.append(request)

        return httpx.Response(
            200,
            json={
                "payment_id": "SIM-DASHBOARD-001",
                "payee_id": payee.payee_id,
                "amount_minor": bill.amount_minor,
                "currency": bill.currency,
                "reference": bill.invoice_reference,
                "status": "SUCCEEDED",
                "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
                "created_at": "2026-11-28T10:00:00+00:00",
            },
        )

    app = create_app(db_path)

    original_payment_client = app.state.payment_client
    original_payment_client.close()

    mock_payment_client = PaymentClient(
        transport=httpx.MockTransport(payment_handler)
    )
    app.state.payment_client = mock_payment_client
    app.state.gateway.payment_client = mock_payment_client

    with TestClient(app) as test_client:
        yield {
            "client": test_client,
            "app": app,
            "db_path": db_path,
            "owner_token": owner_token,
            "provider_calls": provider_calls,
            "bill": bill,
            "payee": payee,
        }

    mock_payment_client.close()


def login(dashboard):
    response = dashboard["client"].post(
        "/api/login",
        json={"owner_token": dashboard["owner_token"]},
    )
    assert response.status_code == 200
    assert response.json()["authenticated"] is True

    csrf_token = response.json()["csrf_token"]
    assert isinstance(csrf_token, str)
    assert len(csrf_token) >= 32

    return {"X-CSRF-Token": csrf_token}


def test_health_endpoint_is_available_without_authentication(dashboard):
    response = dashboard["client"].get("/health")

    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_dashboard_requires_authentication(dashboard):
    response = dashboard["client"].get("/api/status")

    assert response.status_code == 401


def test_invalid_owner_token_is_rejected(dashboard):
    response = dashboard["client"].post(
        "/api/login",
        json={"owner_token": "incorrect-owner-token"},
    )

    assert response.status_code == 401


def test_successful_login_creates_authenticated_session(dashboard):
    headers = login(dashboard)

    response = dashboard["client"].get("/api/session")

    assert response.status_code == 200
    assert response.json()["authenticated"] is True
    assert response.json()["csrf_token"] == headers["X-CSRF-Token"]


def test_state_changing_request_requires_csrf_token(dashboard):
    login(dashboard)

    response = dashboard["client"].post(
        "/api/kill-switch/halt",
        json={"reason": "Testing CSRF protection"},
    )

    assert response.status_code == 403


def test_dashboard_applies_security_headers(dashboard):
    response = dashboard["client"].get("/")

    assert response.status_code == 200
    assert "default-src 'self'" in response.headers["content-security-policy"]
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.headers["x-frame-options"] == "DENY"
    assert response.headers["referrer-policy"] == "no-referrer"
    assert response.headers["cache-control"] == "no-store"


def test_status_exposes_safe_metadata_and_integrity_hash(dashboard):
    headers = login(dashboard)

    prepare_response = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )
    assert prepare_response.status_code == 200

    response = dashboard["client"].get("/api/status")

    assert response.status_code == 200
    payload = response.json()

    assert len(payload["items"]) == 1
    assert len(payload["effects"]) == 1
    assert len(payload["payees"]) == 1

    effect = payload["effects"][0]
    assert len(effect["request_hash"]) == 64
    assert "idempotency_key" not in effect

    payee = payload["payees"][0]
    assert payee["payee_id"] == "PAYEE-DASHBOARD-001"
    assert "account_identifier" not in payee
    assert "beneficiary_name" not in payee

    assert "auth_evidence_json" not in payload["items"][0]
    assert "SYNTHETIC-ACCOUNT-DASHBOARD" not in response.text


def test_prepare_payment_creates_intent_without_provider_submission(dashboard):
    headers = login(dashboard)

    response = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )

    assert response.status_code == 200

    preview = response.json()["preview"]

    assert preview["state"] == "INTENT"
    assert preview["payee_id"] == "PAYEE-DASHBOARD-001"
    assert preview["amount_minor"] == 125000
    assert len(preview["request_hash"]) == 64

    assert "account_identifier" not in preview
    assert "beneficiary_name" not in preview

    assert dashboard["provider_calls"] == []


def test_approval_requires_exact_confirmation_phrase(dashboard):
    headers = login(dashboard)

    prepared = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )
    assert prepared.status_code == 200

    preview = prepared.json()["preview"]

    response = dashboard["client"].post(
        f"/api/effects/{preview['effect_id']}/approve",
        headers=headers,
        json={
            "confirmation": "YES",
            "request_hash": preview["request_hash"],
        },
    )

    assert response.status_code == 400
    assert dashboard["provider_calls"] == []


def test_approval_submits_one_payment_and_persists_success(dashboard):
    headers = login(dashboard)

    prepared = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )
    assert prepared.status_code == 200

    preview = prepared.json()["preview"]

    status = dashboard["client"].get(
        "/api/status",
    )
    assert status.status_code == 200

    effect = status.json()["effects"][0]
    assert effect["request_hash"] == preview["request_hash"]

    response = dashboard["client"].post(
        f"/api/effects/{preview['effect_id']}/approve",
        headers=headers,
        json={
            "confirmation": "APPROVE PAYMENT",
            "request_hash": effect["request_hash"],
        },
    )

    assert response.status_code == 200
    assert response.json()["effect"]["state"] == "SUCCEEDED"
    assert response.json()["effect"]["provider_payment_id"] == "SIM-DASHBOARD-001"

    assert len(dashboard["provider_calls"]) == 1

    retry = dashboard["client"].post(
        f"/api/effects/{preview['effect_id']}/approve",
        headers=headers,
        json={
            "confirmation": "APPROVE PAYMENT",
            "request_hash": effect["request_hash"],
        },
    )

    assert retry.status_code == 409
    assert len(dashboard["provider_calls"]) == 1


def test_stale_request_hash_cannot_be_approved(dashboard):
    headers = login(dashboard)

    prepared = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )
    preview = prepared.json()["preview"]

    response = dashboard["client"].post(
        f"/api/effects/{preview['effect_id']}/approve",
        headers=headers,
        json={
            "confirmation": "APPROVE PAYMENT",
            "request_hash": "0" * 64,
        },
    )

    assert response.status_code == 409
    assert dashboard["provider_calls"] == []


def test_kill_switch_halt_and_reset_require_authenticated_csrf(dashboard):
    headers = login(dashboard)

    halt_response = dashboard["client"].post(
        "/api/kill-switch/halt",
        headers=headers,
        json={"reason": "Dashboard integration test"},
    )

    assert halt_response.status_code == 200
    assert halt_response.json()["kill_switch"]["state"] == "HALTED"

    status = dashboard["client"].get("/api/status")
    assert status.status_code == 200
    assert status.json()["dispatch_allowed"] is False

    prepare_response = dashboard["client"].post(
        "/api/items/ITEM-DASHBOARD-001/prepare",
        headers=headers,
        json={},
    )
    assert prepare_response.status_code == 409

    reset_response = dashboard["client"].post(
        "/api/kill-switch/reset",
        headers=headers,
        json={"confirmation": "RESET KILL SWITCH"},
    )

    assert reset_response.status_code == 200
    assert reset_response.json()["kill_switch"]["state"] == "RUNNING"

    status = dashboard["client"].get("/api/status")
    assert status.json()["dispatch_allowed"] is True

    assert dashboard["provider_calls"] == []


def test_kill_switch_reset_requires_exact_confirmation(dashboard):
    headers = login(dashboard)

    halted = dashboard["client"].post(
        "/api/kill-switch/halt",
        headers=headers,
        json={"reason": "Testing reset confirmation"},
    )
    assert halted.status_code == 200

    response = dashboard["client"].post(
        "/api/kill-switch/reset",
        headers=headers,
        json={"confirmation": "RESET"},
    )

    assert response.status_code == 400

    status = dashboard["client"].get("/api/status")
    assert status.json()["kill_switch"]["state"] == "HALTED"


def test_logout_invalidates_authenticated_session(dashboard):
    headers = login(dashboard)

    response = dashboard["client"].post(
        "/api/logout",
        headers=headers,
        json={},
    )

    assert response.status_code == 200
    assert response.json()["authenticated"] is False

    status = dashboard["client"].get("/api/status")
    assert status.status_code == 401
