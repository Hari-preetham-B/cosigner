import json
from pathlib import Path

import dkim
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from cosigner.models import (
    PolicyDecision,
    SenderAuthLevel,
    ValidationOutcome,
)
from cosigner.pipeline.processor import process_email
from cosigner.storage.database import get_connection, get_item


SAMPLE_EMAIL = Path("data/sample_bills/electricity_bill.eml")


def create_pinned_signed_email(tmp_path, monkeypatch):
    """Create a genuinely DKIM-signed test email and its owner-pinned key."""

    raw_message = SAMPLE_EMAIL.read_bytes().removeprefix(b"\xef\xbb\xbf")

    private_key = rsa.generate_private_key(
        public_exponent=65537,
        key_size=2048,
    )

    private_pem = private_key.private_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PrivateFormat.PKCS8,
        encryption_algorithm=serialization.NoEncryption(),
    )

    public_pem = private_key.public_key().public_bytes(
        encoding=serialization.Encoding.PEM,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    signature = dkim.sign(
        raw_message,
        selector=b"cosigner-test",
        domain=b"example-utilities.com",
        privkey=private_pem,
        include_headers=[b"from", b"subject"],
    )

    signed_path = tmp_path / "signed-electricity.eml"
    signed_path.write_bytes(signature + raw_message)

    public_key_path = tmp_path / "public.pem"
    public_key_path.write_bytes(public_pem)

    config_path = tmp_path / "dkim-keys.json"
    config_path.write_text(
        json.dumps(
            {
                "example-utilities.com": {
                    "cosigner-test": "public.pem",
                }
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setenv("COSIGNER_DKIM_KEYS_FILE", str(config_path))

    return signed_path


def test_unsigned_sample_requires_review_and_persists_auth_evidence(
    tmp_path,
    monkeypatch,
):
    monkeypatch.delenv("COSIGNER_DKIM_KEYS_FILE", raising=False)

    db_path = tmp_path / "cosigner.db"
    result = process_email(SAMPLE_EMAIL, db_path)

    assert result.bill.creditor_name == "Example Utilities"
    assert result.bill.amount_minor == 125000
    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED
    assert result.policy_decision == PolicyDecision.REVIEW_REQUIRED
    assert result.auth_evidence.authenticated is False

    stored_item = get_item(db_path, result.bill.item_id)

    assert stored_item is not None
    assert stored_item["state"] == "REVIEW_REQUIRED"

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT auth_evidence_json FROM items WHERE item_id = ?",
            (result.bill.item_id,),
        ).fetchone()

    evidence = json.loads(row["auth_evidence_json"])
    assert evidence["authenticated"] is False
    assert evidence["reason"] == "PINNED_KEY_CONFIGURATION_NOT_SET"
    assert evidence["message_sha256"] == result.auth_evidence.message_sha256


def test_valid_pinned_dkim_signature_can_proceed(tmp_path, monkeypatch):
    signed_email = create_pinned_signed_email(tmp_path, monkeypatch)
    db_path = tmp_path / "cosigner.db"

    result = process_email(signed_email, db_path)

    assert result.validation_outcome == ValidationOutcome.VALID
    assert result.sender_auth_level == SenderAuthLevel.E1_PINNED_DKIM
    assert result.policy_decision == PolicyDecision.PROCEED
    assert result.auth_evidence.authenticated is True
    assert result.auth_evidence.reason == "DKIM_PINNED_KEY_VERIFIED"

    stored_item = get_item(db_path, result.bill.item_id)

    assert stored_item is not None
    assert stored_item["state"] == "READY"

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT auth_evidence_json FROM items WHERE item_id = ?",
            (result.bill.item_id,),
        ).fetchone()

    evidence = json.loads(row["auth_evidence_json"])
    assert evidence["authenticated"] is True
    assert evidence["domain"] == "example-utilities.com"
    assert evidence["selector"] == "cosigner-test"


def test_caller_cannot_supply_sender_authentication_level(tmp_path):
    with pytest.raises(TypeError, match="sender_auth_level"):
        process_email(
            SAMPLE_EMAIL,
            tmp_path / "cosigner.db",
            sender_auth_level=SenderAuthLevel.E2_CHANNEL_ATTESTED,
        )


def test_incomplete_email_does_not_create_database_record(
    tmp_path,
    monkeypatch,
):
    monkeypatch.delenv("COSIGNER_DKIM_KEYS_FILE", raising=False)

    incomplete_file = tmp_path / "incomplete.eml"
    db_path = tmp_path / "cosigner.db"

    incomplete_file.write_text(
        "From: sender@example.com\n"
        "Subject: Incomplete bill\n"
        "Content-Type: text/plain; charset=utf-8\n"
        "\n"
        "Creditor: Example Utilities\n"
        "Amount Due: INR 1,250.00\n",
        encoding="utf-8",
    )

    with pytest.raises(
        ValueError,
        match="could not identify all required bill fields",
    ):
        process_email(incomplete_file, db_path)

    assert not db_path.exists()
