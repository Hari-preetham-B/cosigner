"""Tests for the stateful synthetic payment sandbox."""

from fastapi.testclient import TestClient

from cosigner.sandbox.payment_sandbox import (
    PROVIDER_NAME,
    create_app,
)


def make_request():
    return {
        "payee_id": "PAYEE-001",
        "amount_minor": 125050,
        "currency": "INR",
        "beneficiary_name": "Example Utilities Pvt Ltd",
        "account_identifier": "SYNTHETIC-ACCOUNT-001",
        "reference": "INV-2026-001",
    }


def make_client(tmp_path):
    app = create_app(tmp_path / "payment-sandbox.db")
    return TestClient(app)


def test_sandbox_health_identifies_synthetic_provider(tmp_path):
    client = make_client(tmp_path)

    response = client.get("/health")

    assert response.status_code == 200
    assert response.json() == {
        "status": "ok",
        "provider": PROVIDER_NAME,
        "mode": "SYNTHETIC_ONLY",
    }


def test_payment_creation_and_status_lookup(tmp_path):
    client = make_client(tmp_path)

    response = client.post(
        "/payments",
        json=make_request(),
        headers={"Idempotency-Key": "payment-request-0001"},
    )

    assert response.status_code == 200

    payment = response.json()

    assert payment["payment_id"].startswith("SIM-")
    assert payment["payee_id"] == "PAYEE-001"
    assert payment["amount_minor"] == 125050
    assert payment["currency"] == "INR"
    assert payment["status"] == "SUCCEEDED"
    assert payment["provider"] == PROVIDER_NAME

    assert "account_identifier" not in payment
    assert "beneficiary_name" not in payment

    status_response = client.get(
        f"/payments/{payment['payment_id']}"
    )

    assert status_response.status_code == 200
    assert status_response.json() == payment


def test_identical_idempotent_request_returns_original_payment(tmp_path):
    client = make_client(tmp_path)
    headers = {"Idempotency-Key": "payment-request-0002"}

    first = client.post(
        "/payments",
        json=make_request(),
        headers=headers,
    )
    second = client.post(
        "/payments",
        json=make_request(),
        headers=headers,
    )

    assert first.status_code == 200
    assert second.status_code == 200
    assert second.json() == first.json()


def test_reused_idempotency_key_with_different_amount_is_rejected(tmp_path):
    client = make_client(tmp_path)
    headers = {"Idempotency-Key": "payment-request-0003"}

    first = client.post(
        "/payments",
        json=make_request(),
        headers=headers,
    )

    changed_request = make_request()
    changed_request["amount_minor"] = 999999

    second = client.post(
        "/payments",
        json=changed_request,
        headers=headers,
    )

    assert first.status_code == 200
    assert second.status_code == 409


def test_payment_persists_across_application_instances(tmp_path):
    db_path = tmp_path / "persistent-sandbox.db"

    first_client = TestClient(create_app(db_path))
    response = first_client.post(
        "/payments",
        json=make_request(),
        headers={"Idempotency-Key": "payment-request-0004"},
    )

    assert response.status_code == 200
    payment = response.json()

    second_client = TestClient(create_app(db_path))
    lookup = second_client.get(
        f"/payments/{payment['payment_id']}"
    )

    assert lookup.status_code == 200
    assert lookup.json() == payment


def test_unsupported_currency_is_rejected(tmp_path):
    client = make_client(tmp_path)
    invalid_request = make_request()
    invalid_request["currency"] = "XXX"

    response = client.post(
        "/payments",
        json=invalid_request,
        headers={"Idempotency-Key": "payment-request-0005"},
    )

    assert response.status_code == 422


def test_unknown_payment_returns_not_found(tmp_path):
    client = make_client(tmp_path)

    response = client.get("/payments/SIM-DOES-NOT-EXIST")

    assert response.status_code == 404


def test_missing_idempotency_key_is_rejected(tmp_path):
    client = make_client(tmp_path)

    response = client.post(
        "/payments",
        json=make_request(),
    )

    assert response.status_code == 422


def test_payment_can_be_found_by_idempotency_key(tmp_path):
    client = make_client(tmp_path)
    key = "payment-request-lookup-001"

    created = client.post(
        "/payments",
        json=make_request(),
        headers={"Idempotency-Key": key},
    )
    lookup = client.get(f"/payments/by-idempotency/{key}")

    assert created.status_code == 200
    assert lookup.status_code == 200
    assert lookup.json() == created.json()


def test_unknown_idempotency_key_returns_not_found(tmp_path):
    client = make_client(tmp_path)

    response = client.get(
        "/payments/by-idempotency/payment-request-missing-001"
    )

    assert response.status_code == 404
