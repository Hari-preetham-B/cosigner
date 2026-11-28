import json

import dkim
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from cosigner.authentication.pinned_dkim import verify_pinned_dkim


DOMAIN = "example-utilities.com"
SELECTOR = "cosigner-test"


def make_key_pair():
    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.TraditionalOpenSSL,
        encryption_algorithm=serialization.NoEncryption(),
    )

    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    return private_pem, public_pem


def make_message(body=b"Amount Due: INR 1,250.00\r\n"):
    headers = (
        b"From: billing@example-utilities.com\r\n"
        b"To: accounts@example.com\r\n"
        b"Subject: Electricity Bill\r\n"
        b"Date: Sat, 28 Nov 2026 10:00:00 +0530\r\n"
        b"Message-ID: <bill-test@example-utilities.com>\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
    )
    return headers + b"\r\n" + body


def sign_message(message, private_pem, length=False):
    signature = dkim.sign(
        message,
        SELECTOR.encode("ascii"),
        DOMAIN.encode("ascii"),
        private_pem,
        include_headers=[b"from", b"subject"],
        length=length,
    )
    return signature + message


def write_configuration(directory, public_pem):
    key_path = directory / "public.pem"
    config_path = directory / "pinned-keys.json"

    key_path.write_bytes(public_pem)
    config_path.write_text(
        json.dumps({DOMAIN: {SELECTOR: "public.pem"}}),
        encoding="utf-8",
    )

    return config_path


def test_valid_pinned_dkim_signature_is_accepted(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()
    message_path = tmp_path / "valid.eml"
    message_path.write_bytes(
        sign_message(make_message(), private_pem)
    )

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is True
    assert result.domain == DOMAIN
    assert result.selector == SELECTOR
    assert result.reason == "DKIM_PINNED_KEY_VERIFIED"
    assert len(result.message_sha256) == 64


def test_modified_body_invalidates_signature(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()
    signed = sign_message(make_message(), private_pem)

    message_path = tmp_path / "modified.eml"
    message_path.write_bytes(
        signed.replace(b"INR 1,250.00", b"INR 9,999.00")
    )

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "DKIM_SIGNATURE_INVALID"


def test_wrong_pinned_key_is_rejected(tmp_path, monkeypatch):
    signing_private, _ = make_key_pair()
    _, wrong_public = make_key_pair()

    message_path = tmp_path / "wrong-key.eml"
    message_path.write_bytes(
        sign_message(make_message(), signing_private)
    )

    config_path = write_configuration(tmp_path, wrong_public)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False


def test_partial_body_signature_is_rejected(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()
    message_path = tmp_path / "partial.eml"
    message_path.write_bytes(
        sign_message(make_message(), private_pem, length=True)
    )

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "DKIM_PARTIAL_BODY_SIGNATURE_REJECTED"


def test_missing_pinned_key_configuration_fails_closed(
    tmp_path,
    monkeypatch,
):
    private_pem, _ = make_key_pair()
    message_path = tmp_path / "no-config.eml"
    message_path.write_bytes(
        sign_message(make_message(), private_pem)
    )

    monkeypatch.delenv("COSIGNER_DKIM_KEYS_FILE", raising=False)

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "PINNED_KEY_CONFIGURATION_NOT_SET"

def test_multiple_from_addresses_are_rejected(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()

    message = make_message().replace(
        b"From: billing@example-utilities.com",
        (
            b"From: billing@example-utilities.com, "
            b"attacker@example-utilities.com"
        ),
    )

    message_path = tmp_path / "multiple-from.eml"
    message_path.write_bytes(sign_message(message, private_pem))

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "FROM_ADDRESS_INVALID"


def test_duplicate_from_headers_are_rejected(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()

    message = make_message().replace(
        b"To: accounts@example.com",
        (
            b"From: attacker@example-utilities.com\r\n"
            b"To: accounts@example.com"
        ),
    )

    message_path = tmp_path / "duplicate-from.eml"
    message_path.write_bytes(sign_message(message, private_pem))

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "REQUIRED_HEADERS_NOT_UNIQUE"


def test_dkim_domain_mismatch_is_rejected(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()

    message = make_message().replace(
        b"From: billing@example-utilities.com",
        b"From: billing@attacker.example",
    )

    message_path = tmp_path / "domain-mismatch.eml"
    message_path.write_bytes(sign_message(message, private_pem))

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "DKIM_FROM_DOMAIN_MISMATCH"


def test_invalid_dkim_selector_is_rejected(tmp_path, monkeypatch):
    private_pem, public_pem = make_key_pair()

    message = make_message()

    signature = dkim.sign(
        message,
        b"invalid.selector",
        DOMAIN.encode("ascii"),
        private_pem,
        include_headers=[b"from", b"subject"],
    )

    message_path = tmp_path / "invalid-selector.eml"
    message_path.write_bytes(signature + message)

    config_path = write_configuration(tmp_path, public_pem)
    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    result = verify_pinned_dkim(message_path)

    assert result.authenticated is False
    assert result.reason == "DKIM_SELECTOR_INVALID"
