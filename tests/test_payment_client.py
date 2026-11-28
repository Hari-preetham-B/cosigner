"""Tests for the synthetic payment HTTP client."""

import httpx
import pytest

from cosigner.models import (
    Bill,
    EvidenceReference,
    ExtractionMode,
    SourceSegment,
)
from cosigner.models_payee import TrustedPayee
from cosigner.payments.client import (
    PaymentClient,
    PaymentOutcomeUnknown,
    PaymentProviderError,
)


def make_bill(**overrides):
    values = {
        "item_id": "ITEM-001",
        "source_id": "SOURCE-001",
        "creditor_name": "Example Electricity",
        "amount_minor": 125050,
        "currency": "INR",
        "due_date": "2026-12-15",
        "invoice_reference": "INV-001",
        "extraction_mode": ExtractionMode.RULES_ONLY,
        "evidence": [
            EvidenceReference(
                field_name="amount_minor",
                extracted_value=125050,
                source_text="1250.50",
                source_segment=SourceSegment.BODY_VISIBLE,
                extractor_identity="G1_STUB_EXTRACTOR",
                deterministic_value=125050,
            )
        ],
    }
    values.update(overrides)
    return Bill(**values)


def make_payee(**overrides):
    values = {
        "payee_id": "PAYEE-001",
        "creditor_name": "Example Electricity",
        "currency": "INR",
        "beneficiary_name": "Example Power Ltd",
        "account_identifier": "SYNTHETIC-ACCOUNT-001",
        "active": True,
        "version": 1,
    }
    values.update(overrides)
    return TrustedPayee(**values)


def successful_response(request):
    payload = __import__("json").loads(request.content)
    return httpx.Response(
        200,
        json={
            "payment_id": "SIM-123456",
            "payee_id": payload["payee_id"],
            "amount_minor": payload["amount_minor"],
            "currency": payload["currency"],
            "reference": payload["reference"],
            "status": "SUCCEEDED",
            "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
            "created_at": "2026-11-28T10:00:00+00:00",
        },
    )


def test_submit_uses_trusted_payee_destination_details():
    captured = {}

    def handler(request):
        captured.update(__import__("json").loads(request.content))
        return successful_response(request)

    transport = httpx.MockTransport(handler)

    with PaymentClient(transport=transport) as client:
        result = client.submit(
            make_bill(),
            make_payee(),
            "stable-payment-key-001",
        )

    assert result.payment_id == "SIM-123456"
    assert captured["beneficiary_name"] == "Example Power Ltd"
    assert captured["account_identifier"] == "SYNTHETIC-ACCOUNT-001"
    assert captured["amount_minor"] == 125050
    assert captured["reference"] == "INV-001"


def test_submit_rejects_inactive_payee_before_http_request():
    def handler(request):
        pytest.fail("No HTTP request should be made.")

    with PaymentClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(ValueError, match="Inactive"):
            client.submit(
                make_bill(),
                make_payee(active=False),
                "stable-payment-key-002",
            )


def test_submit_rejects_creditor_mismatch():
    with PaymentClient(
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Unexpected HTTP request.")
        )
    ) as client:
        with pytest.raises(ValueError, match="creditor"):
            client.submit(
                make_bill(),
                make_payee(creditor_name="Different Creditor"),
                "stable-payment-key-003",
            )


def test_submit_rejects_currency_mismatch():
    with PaymentClient(
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Unexpected HTTP request.")
        )
    ) as client:
        with pytest.raises(ValueError, match="currency"):
            client.submit(
                make_bill(),
                make_payee(currency="USD"),
                "stable-payment-key-004",
            )


def test_submit_rejects_invalid_idempotency_key():
    with PaymentClient(
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Unexpected HTTP request.")
        )
    ) as client:
        with pytest.raises(ValueError, match="Idempotency"):
            client.submit(make_bill(), make_payee(), "short")


def test_submit_classifies_transport_failure_as_unknown():
    def handler(request):
        raise httpx.ConnectError("Connection lost", request=request)

    with PaymentClient(transport=httpx.MockTransport(handler)) as client:
        with pytest.raises(PaymentOutcomeUnknown, match="Reconcile"):
            client.submit(
                make_bill(),
                make_payee(),
                "stable-payment-key-006",
            )


def test_submit_classifies_server_error_as_unknown():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(503, json={"detail": "Unavailable"})
    )

    with PaymentClient(transport=transport) as client:
        with pytest.raises(PaymentOutcomeUnknown, match="Reconcile"):
            client.submit(
                make_bill(),
                make_payee(),
                "stable-payment-key-007",
            )


def test_submit_classifies_provider_conflict_as_definite_rejection():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(409, json={"detail": "Conflict"})
    )

    with PaymentClient(transport=transport) as client:
        with pytest.raises(PaymentProviderError, match="409"):
            client.submit(
                make_bill(),
                make_payee(),
                "stable-payment-key-008",
            )


def test_submit_classifies_mismatched_response_as_unknown():
    def handler(request):
        response = successful_response(request)
        payload = response.json()
        payload["amount_minor"] += 1
        return httpx.Response(200, json=payload)

    with PaymentClient(
        transport=httpx.MockTransport(handler)
    ) as client:
        with pytest.raises(PaymentOutcomeUnknown, match="does not match"):
            client.submit(
                make_bill(),
                make_payee(),
                "stable-payment-key-009",
            )


def test_get_payment_returns_provider_status():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(
            200,
            json={
                "payment_id": "SIM-123456",
                "payee_id": "PAYEE-001",
                "amount_minor": 125050,
                "currency": "INR",
                "reference": "INV-001",
                "status": "SUCCEEDED",
                "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
                "created_at": "2026-11-28T10:00:00+00:00",
            },
        )
    )

    with PaymentClient(transport=transport) as client:
        result = client.get_payment("SIM-123456")

    assert result.payment_id == "SIM-123456"
    assert result.status == "SUCCEEDED"


def test_lookup_by_idempotency_key_returns_payment():
    captured = {}

    def handler(request):
        captured["url"] = str(request.url)
        return httpx.Response(
            200,
            json={
                "payment_id": "SIM-LOOKUP-001",
                "payee_id": "PAYEE-001",
                "amount_minor": 125050,
                "currency": "INR",
                "reference": "INV-001",
                "status": "SUCCEEDED",
                "provider": "COSIGNER_FAKE_PAYMENT_SANDBOX",
                "created_at": "2026-11-28T10:00:00+00:00",
            },
        )

    with PaymentClient(transport=httpx.MockTransport(handler)) as client:
        result = client.get_payment_by_idempotency_key(
            "stable-payment-key-lookup-001"
        )

    assert result.payment_id == "SIM-LOOKUP-001"
    assert captured["url"].endswith(
        "/payments/by-idempotency/stable-payment-key-lookup-001"
    )


def test_lookup_by_idempotency_key_distinguishes_not_found():
    from cosigner.payments.client import PaymentNotFound

    transport = httpx.MockTransport(
        lambda request: httpx.Response(404, json={"detail": "Not found"})
    )

    with PaymentClient(transport=transport) as client:
        with pytest.raises(PaymentNotFound):
            client.get_payment_by_idempotency_key(
                "stable-payment-key-lookup-002"
            )


def test_lookup_by_idempotency_key_keeps_server_error_unknown():
    transport = httpx.MockTransport(
        lambda request: httpx.Response(503, json={"detail": "Unavailable"})
    )

    with PaymentClient(transport=transport) as client:
        with pytest.raises(PaymentOutcomeUnknown):
            client.get_payment_by_idempotency_key(
                "stable-payment-key-lookup-003"
            )


def test_lookup_by_idempotency_key_rejects_invalid_key():
    with PaymentClient(
        transport=httpx.MockTransport(
            lambda request: pytest.fail("Unexpected HTTP request.")
        )
    ) as client:
        with pytest.raises(ValueError, match="Idempotency"):
            client.get_payment_by_idempotency_key("short")
