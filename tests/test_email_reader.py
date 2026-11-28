
from pathlib import Path

import pytest

from cosigner.ingestion.email_reader import read_eml


SAMPLE_EMAIL = Path("data/sample_bills/electricity_bill.eml")


def test_reads_sample_email():
    email = read_eml(SAMPLE_EMAIL)

    assert email.source_id == "electricity_bill.eml"
    assert email.message_id == "<bill-001@example-utilities.com>"
    assert email.sender_claim == "billing@example-utilities.com"
    assert email.subject_claim == "Electricity Bill - December 2026"
    assert "INR 1,250.00" in email.body_text


def test_sender_claim_is_not_authentication():
    email = read_eml(SAMPLE_EMAIL)

    # Parsing a sender header does not authenticate its identity.
    assert email.sender_claim is not None
    assert not hasattr(email, "authenticated_sender")


def test_preserves_raw_headers():
    email = read_eml(SAMPLE_EMAIL)

    header_names = [name.lower() for name, _ in email.raw_headers]

    assert "from" in header_names
    assert "subject" in header_names
    assert "message-id" in header_names


def test_rejects_missing_email_file(tmp_path):
    missing_file = tmp_path / "missing.eml"

    with pytest.raises(FileNotFoundError):
        read_eml(missing_file)


def test_rejects_unsupported_file_extension(tmp_path):
    unsupported_file = tmp_path / "message.txt"
    unsupported_file.write_text("Not an email")

    with pytest.raises(ValueError, match="Only .eml files are supported"):
        read_eml(unsupported_file)


def test_rejects_email_with_parsing_defects(tmp_path):
    malformed_file = tmp_path / "malformed.eml"

    malformed_file.write_bytes(
        b"From: sender@example.com\n"
        b"Subject: Broken email\n"
        b"This is not a valid header line\n"
        b"\n"
        b"Test body"
    )

    with pytest.raises(ValueError, match="parsing defects"):
        read_eml(malformed_file)


def test_reads_email_with_utf8_bom(tmp_path):
    bom_file = tmp_path / "bom.eml"

    bom_file.write_bytes(
        b"\xef\xbb\xbf"
        b"From: sender@example.com\r\n"
        b"Subject: BOM test\r\n"
        b"Content-Type: text/plain; charset=utf-8\r\n"
        b"\r\n"
        b"Test body"
    )

    email = read_eml(bom_file)

    assert email.sender_claim == "sender@example.com"
    assert email.subject_claim == "BOM test"
    assert "Test body" in email.body_text
