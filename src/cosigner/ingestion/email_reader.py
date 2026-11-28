
"""
Read .eml files into an untrusted, structured representation.

Email content is data only. It must never be treated as
instructions or as proof of sender authentication.
"""

from dataclasses import dataclass
from email import policy
from email.parser import BytesParser
from pathlib import Path


@dataclass(frozen=True)
class ParsedEmail:
    source_id: str
    message_id: str | None
    sender_claim: str | None
    recipient_claim: str | None
    subject_claim: str | None
    date_claim: str | None
    body_text: str
    raw_headers: tuple[tuple[str, str], ...]


def read_eml(path: str | Path) -> ParsedEmail:
    """Read and parse an RFC-compatible .eml file."""

    email_path = Path(path)

    if not email_path.is_file():
        raise FileNotFoundError(f"Email file not found: {email_path}")

    if email_path.suffix.lower() != ".eml":
        raise ValueError("Only .eml files are supported")

    raw_bytes = email_path.read_bytes()

    # Remove an optional UTF-8 BOM.
    raw_bytes = raw_bytes.removeprefix(b"\xef\xbb\xbf")

    # Normalise line endings to RFC-compatible CRLF.
    raw_bytes = raw_bytes.replace(b"\r\n", b"\n")
    raw_bytes = raw_bytes.replace(b"\r", b"\n")
    raw_bytes = raw_bytes.replace(b"\n", b"\r\n")

    # Parse the email after normalisation.
    message = BytesParser(policy=policy.default).parsebytes(raw_bytes)

    if message.defects:
        raise ValueError(
            f"Email contains parsing defects: {message.defects}"
        )

    body_parts: list[str] = []

    if message.is_multipart():
        for part in message.walk():
            if part.get_content_maintype() != "text":
                continue
            if part.get_content_disposition() == "attachment":
                continue
            if part.get_content_subtype() != "plain":
                continue

            content = part.get_content()
            if isinstance(content, str):
                body_parts.append(content)
    else:
        content = message.get_content()
        if isinstance(content, str):
            body_parts.append(content)

    return ParsedEmail(
        source_id=email_path.name,
        message_id=message.get("Message-ID"),
        sender_claim=message.get("From"),
        recipient_claim=message.get("To"),
        subject_claim=message.get("Subject"),
        date_claim=message.get("Date"),
        body_text="\n".join(body_parts),
        raw_headers=tuple(
            (name, str(value))
            for name, value in message.items()
        ),
    )
