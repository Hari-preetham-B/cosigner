"""Persistent owner authentication for the Cosigner dashboard."""

import hashlib
import hmac
import secrets
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from cosigner.storage.database import get_connection, initialize_database


class DashboardAuthError(RuntimeError):
    """Raised when dashboard authentication state is unavailable."""


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def provision_dashboard_auth(db_path: str | Path) -> str | None:
    """Provision first-run credentials and return the owner token once.

    A persistent metadata marker prevents automatic credential regeneration
    if the dashboard authentication table is subsequently deleted.
    """

    initialize_database(db_path)

    owner_token = secrets.token_urlsafe(48)
    session_secret = secrets.token_urlsafe(64)

    with get_connection(db_path) as connection:
        connection.execute("BEGIN IMMEDIATE")

        connection.execute(
            """
            CREATE TABLE IF NOT EXISTS app_metadata (
                metadata_key TEXT PRIMARY KEY,
                metadata_value TEXT NOT NULL
            )
            """
        )

        marker = connection.execute(
            """
            SELECT metadata_value
            FROM app_metadata
            WHERE metadata_key = 'dashboard_auth_provisioned'
            """
        ).fetchone()

        table_existed = connection.execute(
            """
            SELECT 1
            FROM sqlite_master
            WHERE type = 'table' AND name = 'dashboard_auth'
            """
        ).fetchone() is not None

        if table_existed:
            existing = connection.execute(
                """
                SELECT singleton_id
                FROM dashboard_auth
                WHERE singleton_id = 1
                """
            ).fetchone()

            if existing is not None:
                if marker is None:
                    connection.execute(
                        """
                        INSERT INTO app_metadata (
                            metadata_key, metadata_value
                        )
                        VALUES ('dashboard_auth_provisioned', '1')
                        """
                    )
                return None

            raise DashboardAuthError(
                "Dashboard authentication state is missing. "
                "Refusing automatic credential regeneration."
            )

        if marker is not None:
            raise DashboardAuthError(
                "Dashboard authentication table is missing after "
                "initial provisioning. Refusing automatic credential "
                "regeneration."
            )

        connection.execute(
            """
            CREATE TABLE dashboard_auth (
                singleton_id INTEGER PRIMARY KEY CHECK (singleton_id = 1),
                owner_token_hash TEXT NOT NULL,
                session_secret TEXT NOT NULL,
                created_at TEXT NOT NULL
            )
            """
        )

        connection.execute(
            """
            INSERT INTO dashboard_auth (
                singleton_id,
                owner_token_hash,
                session_secret,
                created_at
            )
            VALUES (1, ?, ?, ?)
            """,
            (
                _token_hash(owner_token),
                session_secret,
                datetime.now(timezone.utc).isoformat(),
            ),
        )

        connection.execute(
            """
            INSERT INTO app_metadata (
                metadata_key, metadata_value
            )
            VALUES ('dashboard_auth_provisioned', '1')
            """
        )

    return owner_token


def verify_owner_token(
    db_path: str | Path,
    supplied_token: str,
) -> bool:
    """Verify an owner token using constant-time hash comparison."""

    if not isinstance(supplied_token, str) or not supplied_token:
        return False

    try:
        with get_connection(db_path) as connection:
            row = connection.execute(
                """
                SELECT owner_token_hash
                FROM dashboard_auth
                WHERE singleton_id = 1
                """
            ).fetchone()
    except sqlite3.Error:
        return False

    if row is None:
        return False

    return hmac.compare_digest(
        row["owner_token_hash"],
        _token_hash(supplied_token),
    )


def get_session_secret(db_path: str | Path) -> str:
    """Retrieve the persistent session-signing secret."""

    try:
        with get_connection(db_path) as connection:
            row = connection.execute(
                """
                SELECT session_secret
                FROM dashboard_auth
                WHERE singleton_id = 1
                """
            ).fetchone()
    except sqlite3.Error as exc:
        raise DashboardAuthError(
            "Dashboard authentication state is unavailable."
        ) from exc

    if row is None or not row["session_secret"]:
        raise DashboardAuthError(
            "Dashboard session-signing secret is unavailable."
        )

    return row["session_secret"]
