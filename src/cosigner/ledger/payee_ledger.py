"""Trusted payee ledger operations."""

import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from cosigner.models_payee import TrustedPayee
from cosigner.storage.database import get_connection, initialize_database
from cosigner.storage.audit import append_event


def normalize_creditor_name(value: str) -> str:
    """Normalize a creditor name for deterministic exact matching."""

    normalized = unicodedata.normalize("NFKC", value)
    result = " ".join(normalized.casefold().split())

    if not result:
        raise ValueError("Creditor name cannot be empty.")

    return result


def add_trusted_payee(
    db_path: str | Path,
    payee: TrustedPayee,
) -> None:
    """Register an owner-approved payee in the trusted ledger."""

    initialize_database(db_path)

    normalized_name = normalize_creditor_name(payee.creditor_name)
    if not normalized_name:
        raise ValueError("Creditor name cannot be empty after normalization.")

    now = datetime.now(timezone.utc).isoformat()

    with get_connection(db_path) as connection:
        connection.execute(
            """
            INSERT INTO trusted_payees (
                payee_id,
                creditor_name,
                creditor_name_normalized,
                currency,
                beneficiary_name,
                account_identifier,
                active,
                version,
                created_at,
                updated_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                payee.payee_id,
                payee.creditor_name,
                normalized_name,
                payee.currency,
                payee.beneficiary_name,
                payee.account_identifier,
                int(payee.active),
                payee.version,
                now,
                now,
            ),
        )

        append_event(
            connection,
            db_path,
            entity_type="payee",
            entity_id=payee.payee_id,
            event_type="PAYEE_ADDED",
            new_state="ACTIVE" if payee.active else "INACTIVE",
            payload={
                "creditor_name": payee.creditor_name,
                "currency": payee.currency,
                "version": payee.version,
                "active": payee.active,
            },
        )


def find_trusted_payee(
    db_path: str | Path,
    creditor_name: str,
    currency: str,
) -> TrustedPayee | None:
    """Find one active payee using exact normalized name and currency."""

    initialize_database(db_path)

    normalized_name = normalize_creditor_name(creditor_name)

    with get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT
                payee_id,
                creditor_name,
                currency,
                beneficiary_name,
                account_identifier,
                active,
                version
            FROM trusted_payees
            WHERE creditor_name_normalized = ?
              AND currency = ?
              AND active = 1
            """,
            (normalized_name, currency),
        ).fetchall()

    if not rows:
        return None

    if len(rows) != 1:
        raise ValueError("Ambiguous trusted-payee match. Manual review required.")

    row = rows[0]

    return TrustedPayee(
        payee_id=row["payee_id"],
        creditor_name=row["creditor_name"],
        currency=row["currency"],
        beneficiary_name=row["beneficiary_name"],
        account_identifier=row["account_identifier"],
        active=bool(row["active"]),
        version=row["version"],
    )


def get_trusted_payee(
    db_path: str | Path,
    payee_id: str,
) -> TrustedPayee | None:
    """Retrieve a trusted payee by its unique identifier."""

    initialize_database(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT
                payee_id,
                creditor_name,
                currency,
                beneficiary_name,
                account_identifier,
                active,
                version
            FROM trusted_payees
            WHERE payee_id = ?
            """,
            (payee_id,),
        ).fetchone()

    if row is None:
        return None

    return TrustedPayee(
        payee_id=row["payee_id"],
        creditor_name=row["creditor_name"],
        currency=row["currency"],
        beneficiary_name=row["beneficiary_name"],
        account_identifier=row["account_identifier"],
        active=bool(row["active"]),
        version=row["version"],
    )


def list_trusted_payees(
    db_path: str | Path,
) -> list[dict[str, str | int]]:
    """List non-sensitive payee metadata without retrieving account details."""

    initialize_database(db_path)

    with get_connection(db_path) as connection:
        rows = connection.execute(
            """
            SELECT
                payee_id,
                creditor_name,
                currency,
                active,
                version
            FROM trusted_payees
            ORDER BY creditor_name_normalized, currency, payee_id
            """
        ).fetchall()

    return [dict(row) for row in rows]
