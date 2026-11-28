"""Stateful HTTP sandbox for synthetic payments. Never connects to banks."""

import hashlib
import json
import sqlite3
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from fastapi import FastAPI, Header, HTTPException
from pydantic import BaseModel, ConfigDict, Field, field_validator

from cosigner.currency import is_supported_payment_currency


PROVIDER_NAME = "COSIGNER_FAKE_PAYMENT_SANDBOX"


class SandboxPaymentRequest(BaseModel):
    """Strict request contract for a synthetic payment."""

    model_config = ConfigDict(extra="forbid", strict=True)

    payee_id: str = Field(min_length=1, max_length=128)
    amount_minor: int = Field(gt=0)
    currency: str = Field(min_length=3, max_length=3)
    beneficiary_name: str = Field(min_length=1, max_length=200)
    account_identifier: str = Field(min_length=1, max_length=256)
    reference: str = Field(min_length=1, max_length=256)

    @field_validator("currency")
    @classmethod
    def validate_currency(cls, value: str) -> str:
        if not is_supported_payment_currency(value):
            raise ValueError("Unsupported payment currency.")
        return value

    @field_validator("payee_id", "beneficiary_name", "account_identifier", "reference")
    @classmethod
    def reject_whitespace_only(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Payment fields cannot contain only whitespace.")
        return value


class SandboxPaymentResponse(BaseModel):
    """Public payment response. Never contains account details."""

    payment_id: str
    payee_id: str
    amount_minor: int
    currency: str
    reference: str
    status: Literal["SUCCEEDED"]
    provider: str
    created_at: str


def _connect(db_path: Path) -> sqlite3.Connection:
    connection = sqlite3.connect(db_path, timeout=10)
    connection.row_factory = sqlite3.Row
    return connection


def _initialize(db_path: Path) -> None:
    db_path.parent.mkdir(parents=True, exist_ok=True)

    connection = _connect(db_path)
    try:
        connection.execute("PRAGMA journal_mode = WAL")
        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS sandbox_payments (
                payment_id TEXT PRIMARY KEY,
                idempotency_key TEXT NOT NULL UNIQUE,
                request_hash TEXT NOT NULL,
                payee_id TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                currency TEXT NOT NULL CHECK (length(currency) = 3),
                reference TEXT NOT NULL,
                status TEXT NOT NULL CHECK (status = 'SUCCEEDED'),
                provider TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )
        connection.commit()
    finally:
        connection.close()


def _public_response(row: sqlite3.Row) -> dict:
    return {
        "payment_id": row["payment_id"],
        "payee_id": row["payee_id"],
        "amount_minor": row["amount_minor"],
        "currency": row["currency"],
        "reference": row["reference"],
        "status": row["status"],
        "provider": row["provider"],
        "created_at": row["created_at"],
    }


def create_app(db_path: str | Path = "data/payment_sandbox.db") -> FastAPI:
    """Create an isolated payment sandbox backed by a persistent SQLite file."""

    database_path = Path(db_path)
    _initialize(database_path)

    app = FastAPI(
        title="Cosigner Synthetic Payment Sandbox",
        version="1.0.0",
        description=(
            "Local fake-money payment provider. "
            "No real banking or payment rails are connected."
        ),
    )

    @app.get("/health")
    def health() -> dict[str, str]:
        return {
            "status": "ok",
            "provider": PROVIDER_NAME,
            "mode": "SYNTHETIC_ONLY",
        }

    @app.post("/payments", response_model=SandboxPaymentResponse)
    def create_payment(
        payment: SandboxPaymentRequest,
        idempotency_key: str = Header(
            ...,
            alias="Idempotency-Key",
            min_length=16,
            max_length=128,
        ),
    ) -> dict:
        payload = payment.model_dump(mode="json")
        canonical_payload = json.dumps(
            payload,
            sort_keys=True,
            separators=(",", ":"),
        )
        request_hash = hashlib.sha256(
            canonical_payload.encode("utf-8")
        ).hexdigest()

        connection = _connect(database_path)

        try:
            connection.execute("BEGIN IMMEDIATE")

            existing = connection.execute(
                """
                SELECT *
                FROM sandbox_payments
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()

            if existing is not None:
                if existing["request_hash"] != request_hash:
                    connection.rollback()
                    raise HTTPException(
                        status_code=409,
                        detail="Idempotency key was already used for a different payment.",
                    )

                result = _public_response(existing)
                connection.commit()
                return result

            payment_id = f"SIM-{uuid.uuid4().hex}"
            created_at = datetime.now(timezone.utc).isoformat()

            connection.execute(
                """
                INSERT INTO sandbox_payments (
                    payment_id,
                    idempotency_key,
                    request_hash,
                    payee_id,
                    amount_minor,
                    currency,
                    reference,
                    status,
                    provider,
                    created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    payment_id,
                    idempotency_key,
                    request_hash,
                    payment.payee_id,
                    payment.amount_minor,
                    payment.currency,
                    payment.reference,
                    "SUCCEEDED",
                    PROVIDER_NAME,
                    created_at,
                ),
            )

            row = connection.execute(
                "SELECT * FROM sandbox_payments WHERE payment_id = ?",
                (payment_id,),
            ).fetchone()

            connection.commit()
            return _public_response(row)

        except HTTPException:
            raise
        except sqlite3.Error:
            connection.rollback()
            raise HTTPException(
                status_code=503,
                detail="Synthetic payment provider storage is unavailable.",
            )
        finally:
            connection.close()

    @app.get(
        "/payments/by-idempotency/{idempotency_key}",
        response_model=SandboxPaymentResponse,
    )
    def get_payment_by_idempotency_key(idempotency_key: str) -> dict:
        connection = _connect(database_path)
        try:
            row = connection.execute(
                """
                SELECT *
                FROM sandbox_payments
                WHERE idempotency_key = ?
                """,
                (idempotency_key,),
            ).fetchone()
        finally:
            connection.close()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Synthetic payment not found for idempotency key.",
            )

        return _public_response(row)

    @app.get(
        "/payments/{payment_id}",
        response_model=SandboxPaymentResponse,
    )
    def get_payment(payment_id: str) -> dict:
        connection = _connect(database_path)
        try:
            row = connection.execute(
                """
                SELECT *
                FROM sandbox_payments
                WHERE payment_id = ?
                """,
                (payment_id,),
            ).fetchone()
        finally:
            connection.close()

        if row is None:
            raise HTTPException(
                status_code=404,
                detail="Synthetic payment not found.",
            )

        return _public_response(row)

    return app
