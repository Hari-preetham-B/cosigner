"""Atomic CSV import for the trusted-payee ledger."""

import csv
import re
from datetime import datetime, timezone
from pathlib import Path

from pydantic import ValidationError

from cosigner.ledger.payee_ledger import normalize_creditor_name
from cosigner.models_payee import TrustedPayee
from cosigner.storage.database import get_connection, initialize_database
from cosigner.storage.audit import append_event


EXPECTED_COLUMNS = (
    "payee_id",
    "creditor_name",
    "currency",
    "beneficiary_name",
    "account_identifier",
    "active",
    "version",
)


def parse_payee_csv(csv_path: str | Path) -> list[TrustedPayee]:
    """Parse and validate every CSV record without modifying the database."""

    path = Path(csv_path)

    if not path.is_file():
        raise FileNotFoundError("Trusted-payee CSV file does not exist.")

    payees: list[TrustedPayee] = []
    seen_ids: set[str] = set()
    seen_creditors: set[tuple[str, str]] = set()

    try:
        with path.open("r", encoding="utf-8-sig", newline="") as csv_file:
            reader = csv.DictReader(csv_file, strict=True)

            headers = reader.fieldnames

            if headers is None:
                raise ValueError("CSV file is empty or has no header.")

            if len(headers) != len(set(headers)):
                raise ValueError("CSV contains duplicate column names.")

            if tuple(headers) != EXPECTED_COLUMNS:
                raise ValueError(
                    "CSV must contain exactly the seven documented columns."
                )

            for row in reader:
                if None in row:
                    raise ValueError(
                        f"CSV record at line {reader.line_num} has extra columns."
                    )

                if any(value is None for value in row.values()):
                    raise ValueError(
                        f"CSV record at line {reader.line_num} has missing columns."
                    )

                if not any(value.strip() for value in row.values()):
                    raise ValueError(
                        f"CSV record at line {reader.line_num} is empty."
                    )

                active_text = row["active"]

                if active_text not in {"true", "false"}:
                    raise ValueError(
                        f"CSV record at line {reader.line_num} "
                        "must specify active as exactly true or false."
                    )

                version_text = row["version"]

                if not re.fullmatch(r"[0-9]+", version_text):
                    raise ValueError(
                        f"CSV record at line {reader.line_num} "
                        "must specify version as a positive integer."
                    )

                try:
                    payee = TrustedPayee(
                        payee_id=row["payee_id"],
                        creditor_name=row["creditor_name"],
                        currency=row["currency"],
                        beneficiary_name=row["beneficiary_name"],
                        account_identifier=row["account_identifier"],
                        active=active_text == "true",
                        version=int(version_text),
                    )
                except (ValidationError, ValueError) as exc:
                    raise ValueError(
                        f"Invalid trusted-payee record at line {reader.line_num}."
                    ) from exc

                normalized_name = normalize_creditor_name(
                    payee.creditor_name
                )

                if payee.payee_id in seen_ids:
                    raise ValueError("CSV contains a duplicate payee ID.")

                creditor_key = (normalized_name, payee.currency)

                if creditor_key in seen_creditors:
                    raise ValueError(
                        "CSV contains duplicate normalized creditor "
                        "names for the same currency."
                    )

                seen_ids.add(payee.payee_id)
                seen_creditors.add(creditor_key)
                payees.append(payee)

    except csv.Error as exc:
        raise ValueError("CSV file contains malformed CSV syntax.") from exc
    except UnicodeDecodeError as exc:
        raise ValueError("CSV file must contain valid UTF-8 text.") from exc

    if not payees:
        raise ValueError("CSV contains no trusted-payee records.")

    return payees


def import_trusted_payees(
    db_path: str | Path,
    csv_path: str | Path,
) -> int:
    """Validate and atomically import trusted-payee records.

    Returns the number of records imported.

    Existing payees are never overwritten. If any record conflicts
    with existing data, the entire import is rolled back.
    """

    payees = parse_payee_csv(csv_path)

    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        existing_ids = {
            row["payee_id"]
            for row in connection.execute(
                "SELECT payee_id FROM trusted_payees"
            ).fetchall()
        }

        existing_creditors = {
            (row["creditor_name_normalized"], row["currency"])
            for row in connection.execute(
                """
                SELECT creditor_name_normalized, currency
                FROM trusted_payees
                """
            ).fetchall()
        }

        for payee in payees:
            normalized_name = normalize_creditor_name(
                payee.creditor_name
            )

            if payee.payee_id in existing_ids:
                raise ValueError(
                    "Import conflicts with an existing payee ID."
                )

            if (normalized_name, payee.currency) in existing_creditors:
                raise ValueError(
                    "Import conflicts with an existing normalized "
                    "creditor and currency."
                )

            existing_ids.add(payee.payee_id)
            existing_creditors.add((normalized_name, payee.currency))


        now = datetime.now(timezone.utc).isoformat()

        connection.executemany(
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
            [
                (
                    payee.payee_id,
                    payee.creditor_name,
                    normalize_creditor_name(payee.creditor_name),
                    payee.currency,
                    payee.beneficiary_name,
                    payee.account_identifier,
                    int(payee.active),
                    payee.version,
                    now,
                    now,
                )
                for payee in payees
            ],
        )

        for payee in payees:
            append_event(
                connection,
                db_path,
                entity_type="payee",
                entity_id=payee.payee_id,
                event_type="PAYEE_IMPORTED",
                new_state="ACTIVE" if payee.active else "INACTIVE",
                payload={
                    "creditor_name": payee.creditor_name,
                    "currency": payee.currency,
                    "version": payee.version,
                    "active": payee.active,
                },
            )

    return len(payees)
