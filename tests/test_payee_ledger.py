import sqlite3

import pytest

from cosigner.ledger.payee_ledger import (
    add_trusted_payee,
    find_trusted_payee,
    get_trusted_payee,
    list_trusted_payees,
    normalize_creditor_name,
)
from cosigner.models_payee import TrustedPayee


def make_payee(
    payee_id="PAYEE-001",
    creditor_name="Example Utilities",
    currency="INR",
    active=True,
    version=1,
):
    return TrustedPayee(
        payee_id=payee_id,
        creditor_name=creditor_name,
        currency=currency,
        beneficiary_name="Example Utilities Pvt Ltd",
        account_identifier="TEST-ACCOUNT-001",
        active=active,
        version=version,
    )


def test_add_and_retrieve_trusted_payee(tmp_path):
    db_path = tmp_path / "cosigner.db"
    payee = make_payee()

    add_trusted_payee(db_path, payee)

    retrieved = get_trusted_payee(db_path, "PAYEE-001")

    assert retrieved == payee


def test_exact_normalized_name_match(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee())

    result = find_trusted_payee(
        db_path,
        "  EXAMPLE   UTILITIES  ",
        "INR",
    )

    assert result is not None
    assert result.payee_id == "PAYEE-001"


def test_unknown_creditor_does_not_match(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee())

    result = find_trusted_payee(
        db_path,
        "Unknown Utilities",
        "INR",
    )

    assert result is None


def test_currency_must_match(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee())

    result = find_trusted_payee(
        db_path,
        "Example Utilities",
        "USD",
    )

    assert result is None


def test_inactive_payee_is_not_returned(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee(active=False))

    result = find_trusted_payee(
        db_path,
        "Example Utilities",
        "INR",
    )

    assert result is None


def test_duplicate_payee_id_is_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee())

    with pytest.raises(sqlite3.IntegrityError):
        add_trusted_payee(db_path, make_payee())


def test_ambiguous_normalized_name_requires_review(tmp_path):
    db_path = tmp_path / "cosigner.db"

    add_trusted_payee(
        db_path,
        make_payee(payee_id="PAYEE-001"),
    )
    add_trusted_payee(
        db_path,
        make_payee(
            payee_id="PAYEE-002",
            creditor_name="  example   utilities  ",
        ),
    )

    with pytest.raises(ValueError, match="Ambiguous"):
        find_trusted_payee(
            db_path,
            "Example Utilities",
            "INR",
        )


def test_normalization_uses_nfkc_and_casefold():
    assert normalize_creditor_name("  ＥＸＡＭＰＬＥ  Utilities ") == (
        "example utilities"
    )


def test_blank_name_is_rejected():
    with pytest.raises(ValueError):
        normalize_creditor_name("   ")

@pytest.mark.parametrize(
    "field,value",
    [
        ("currency", "inr"),
        ("currency", "IN"),
        ("currency", "INR1"),
        ("account_identifier", ""),
        ("account_identifier", "   "),
        ("creditor_name", ""),
        ("creditor_name", "   "),
        ("beneficiary_name", ""),
        ("beneficiary_name", "   "),
        ("payee_id", "PAYEE 001"),
        ("payee_id", ""),
        ("version", 0),
        ("version", -1),
        ("version", 1.5),
    ],
)
def test_invalid_payee_records_are_rejected(field, value):
    from pydantic import ValidationError

    data = make_payee().model_dump()
    data[field] = value

    with pytest.raises(ValidationError):
        TrustedPayee(**data)


@pytest.mark.parametrize("currency", ["INR", "USD", "EUR", "GBP"])
def test_trusted_payee_accepts_supported_payment_currencies(currency):
    payee = make_payee(currency=currency)
    assert payee.currency == currency


@pytest.mark.parametrize(
    "currency",
    ["XXX", "XTS", "XAU", "DEM", "ABC", "inr", "IN", "INR1"],
)
def test_trusted_payee_rejects_unsupported_payment_currencies(currency):
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        make_payee(currency=currency)


def test_active_status_is_required():
    from pydantic import ValidationError

    data = make_payee().model_dump()
    del data["active"]

    with pytest.raises(ValidationError):
        TrustedPayee(**data)


@pytest.mark.parametrize("active", ["true", "false", 1, 0, None])
def test_active_status_requires_actual_boolean(active):
    from pydantic import ValidationError

    data = make_payee().model_dump()
    data["active"] = active

    with pytest.raises(ValidationError):
        TrustedPayee(**data)


def test_active_status_accepts_actual_boolean():
    assert make_payee(active=True).active is True
    assert make_payee(active=False).active is False


def test_list_trusted_payees_excludes_sensitive_fields(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_payee())

    payees = list_trusted_payees(db_path)

    assert len(payees) == 1
    assert set(payees[0]) == {
        "payee_id",
        "creditor_name",
        "currency",
        "active",
        "version",
    }
    assert payees[0] == {
        "payee_id": "PAYEE-001",
        "creditor_name": "Example Utilities",
        "currency": "INR",
        "active": 1,
        "version": 1,
    }
    assert "beneficiary_name" not in payees[0]
    assert "account_identifier" not in payees[0]
    assert "TEST-ACCOUNT-001" not in str(payees)
    assert "Example Utilities Pvt Ltd" not in str(payees)
