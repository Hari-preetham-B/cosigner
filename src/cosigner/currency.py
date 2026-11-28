"""ISO 4217 validation and payment currency allowlist."""

import pycountry


SUPPORTED_PAYMENT_CURRENCIES = frozenset({
    "INR",
    "USD",
    "EUR",
    "GBP",
})


def is_iso_4217_currency(code: str) -> bool:
    """Return whether a code exists in the current ISO 4217 registry."""

    if not isinstance(code, str):
        return False

    if len(code) != 3 or not code.isascii() or not code.isalpha():
        return False

    currency = pycountry.currencies.get(alpha_3=code)

    return currency is not None


def is_supported_payment_currency(code: str) -> bool:
    """Return whether Cosigner permits the currency for sandbox payments."""

    return (
        is_iso_4217_currency(code)
        and code in SUPPORTED_PAYMENT_CURRENCIES
    )
