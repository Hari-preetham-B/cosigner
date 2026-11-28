"""Offline DKIM verification using owner-pinned RSA public keys."""

from __future__ import annotations

import base64
import hashlib
import json
import os
import re
from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from email.utils import getaddresses
from pathlib import Path

import dkim
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPublicKey


@dataclass(frozen=True)
class DkimVerificationResult:
    authenticated: bool
    domain: str | None
    selector: str | None
    reason: str
    message_sha256: str


_DOMAIN_PATTERN = re.compile(
    r"(?=.{1,253}\Z)"
    r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+"
    r"[a-z]{2,63}\Z",
    re.IGNORECASE,
)

_SELECTOR_PATTERN = re.compile(
    r"[a-z0-9](?:[a-z0-9_-]{0,61}[a-z0-9])?\Z",
    re.IGNORECASE,
)


def _result(
    raw: bytes,
    authenticated: bool,
    reason: str,
    domain: str | None = None,
    selector: str | None = None,
) -> DkimVerificationResult:
    return DkimVerificationResult(
        authenticated=authenticated,
        domain=domain,
        selector=selector,
        reason=reason,
        message_sha256=hashlib.sha256(raw).hexdigest(),
    )


def _load_pinned_key(
    config_path: Path,
    domain: str,
    selector: str,
) -> bytes:
    config = json.loads(config_path.read_text(encoding="utf-8"))

    if not isinstance(config, dict):
        raise ValueError("Pinned-key configuration must be a JSON object.")

    domain_entries = config.get(domain)
    if not isinstance(domain_entries, dict):
        raise ValueError("DKIM domain is not pinned.")

    key_reference = domain_entries.get(selector)
    if not isinstance(key_reference, str) or not key_reference.strip():
        raise ValueError("DKIM selector is not pinned for this domain.")

    key_path = Path(key_reference).expanduser()
    if not key_path.is_absolute():
        key_path = config_path.parent / key_path

    public_key = serialization.load_pem_public_key(key_path.read_bytes())

    if not isinstance(public_key, RSAPublicKey):
        raise ValueError("Pinned DKIM key must be an RSA public key.")

    if public_key.key_size < 2048:
        raise ValueError("Pinned DKIM RSA key must be at least 2048 bits.")

    der_key = public_key.public_bytes(
        encoding=serialization.Encoding.DER,
        format=serialization.PublicFormat.SubjectPublicKeyInfo,
    )

    encoded_key = base64.b64encode(der_key)

    return b"v=DKIM1; k=rsa; p=" + encoded_key


def verify_pinned_dkim(
    message_path: str | Path,
) -> DkimVerificationResult:
    """Verify one DKIM signature using only an owner-pinned public key.

    Configuration is supplied through COSIGNER_DKIM_KEYS_FILE.
    The JSON format maps exact domains and selectors to PEM public-key files.
    Relative key paths are resolved relative to the JSON configuration file.
    Public DNS is never queried.
    """

    path = Path(message_path)

    try:
        raw = path.read_bytes()
    except OSError:
        return _result(b"", False, "MESSAGE_READ_FAILED")

    config_value = os.environ.get("COSIGNER_DKIM_KEYS_FILE")
    if not config_value:
        return _result(raw, False, "PINNED_KEY_CONFIGURATION_NOT_SET")

    config_path = Path(config_value).expanduser()

    try:
        message = BytesParser(policy=policy.default).parsebytes(raw)

        if message.defects:
            return _result(raw, False, "MESSAGE_PARSE_DEFECTS")

        from_headers = message.get_all("From", [])
        subject_headers = message.get_all("Subject", [])
        signature_headers = message.get_all("DKIM-Signature", [])

        if len(from_headers) != 1 or len(subject_headers) != 1:
            return _result(raw, False, "REQUIRED_HEADERS_NOT_UNIQUE")

        if len(signature_headers) != 1:
            return _result(raw, False, "DKIM_SIGNATURE_COUNT_INVALID")

        addresses = getaddresses([str(from_headers[0])])

        if (
            len(addresses) != 1
            or not addresses[0][1]
            or addresses[0][1].count("@") != 1
        ):
            return _result(raw, False, "FROM_ADDRESS_INVALID")

        sender_address = addresses[0][1]
        local_part, from_domain = sender_address.rsplit("@", 1)
        from_domain = from_domain.lower()

        if (
            not local_part
            or len(local_part) > 64
            or not _DOMAIN_PATTERN.fullmatch(from_domain)
        ):
            return _result(raw, False, "FROM_ADDRESS_INVALID")

        if not str(subject_headers[0]).strip():
            return _result(raw, False, "REQUIRED_HEADERS_EMPTY")

        signature_fields = dkim.parse_tag_value(
            str(signature_headers[0]).encode("utf-8")
        )

        algorithm = signature_fields.get(b"a")
        domain_bytes = signature_fields.get(b"d")
        selector_bytes = signature_fields.get(b"s")
        signed_headers = signature_fields.get(b"h")

        if algorithm != b"rsa-sha256":
            return _result(raw, False, "DKIM_ALGORITHM_NOT_ALLOWED")

        if b"l" in signature_fields:
            return _result(raw, False, "DKIM_PARTIAL_BODY_SIGNATURE_REJECTED")

        if not domain_bytes or not selector_bytes or not signed_headers:
            return _result(raw, False, "DKIM_REQUIRED_TAG_MISSING")

        domain = domain_bytes.decode("ascii").lower()
        selector = selector_bytes.decode("ascii")

        if not _DOMAIN_PATTERN.fullmatch(domain):
            return _result(raw, False, "DKIM_DOMAIN_INVALID")

        if not _SELECTOR_PATTERN.fullmatch(selector):
            return _result(
                raw,
                False,
                "DKIM_SELECTOR_INVALID",
                domain,
            )

        if domain != from_domain:
            return _result(
                raw,
                False,
                "DKIM_FROM_DOMAIN_MISMATCH",
                domain,
                selector,
            )

        included_headers = [
            value.strip().lower()
            for value in signed_headers.split(b":")
        ]

        if b"from" not in included_headers or b"subject" not in included_headers:
            return _result(
                raw,
                False,
                "FROM_OR_SUBJECT_NOT_SIGNED",
                domain,
                selector,
            )

        pinned_record = _load_pinned_key(
            config_path,
            domain,
            selector,
        )

        expected_query = (
            selector.encode("ascii")
            + b"._domainkey."
            + domain.encode("ascii")
            + b"."
        ).lower()

        def pinned_dns_callback(name: bytes, timeout: int = 5) -> bytes:
            if name.lower() != expected_query:
                raise ValueError("Unexpected DKIM key lookup.")
            return pinned_record

        verifier = dkim.DKIM(raw, minkey=2048)

        if not verifier.verify(dnsfunc=pinned_dns_callback):
            return _result(
                raw,
                False,
                "DKIM_SIGNATURE_INVALID",
                domain,
                selector,
            )

        return _result(
            raw,
            True,
            "DKIM_PINNED_KEY_VERIFIED",
            domain,
            selector,
        )

    except dkim.ValidationError:
        return _result(raw, False, "DKIM_SIGNATURE_INVALID")
    except (OSError, ValueError, UnicodeError, KeyError, TypeError):
        return _result(raw, False, "DKIM_VERIFICATION_ERROR")
    except dkim.DKIMException:
        return _result(raw, False, "DKIM_VERIFICATION_ERROR")
