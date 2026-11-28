import hashlib
import sqlite3

import pytest

from cosigner.dashboard_auth import (
    DashboardAuthError,
    get_session_secret,
    provision_dashboard_auth,
    verify_owner_token,
)
from cosigner.storage.database import get_connection


def test_first_run_provisions_owner_token(tmp_path):
    db_path = tmp_path / "cosigner.db"

    token = provision_dashboard_auth(db_path)

    assert isinstance(token, str)
    assert len(token) >= 40
    assert verify_owner_token(db_path, token)


def test_owner_token_is_stored_only_as_hash(tmp_path):
    db_path = tmp_path / "cosigner.db"
    token = provision_dashboard_auth(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT owner_token_hash
            FROM dashboard_auth
            WHERE singleton_id = 1
            """
        ).fetchone()

    assert row["owner_token_hash"] == hashlib.sha256(
        token.encode("utf-8")
    ).hexdigest()
    assert row["owner_token_hash"] != token


def test_existing_credentials_are_not_regenerated(tmp_path):
    db_path = tmp_path / "cosigner.db"

    original_token = provision_dashboard_auth(db_path)
    second_result = provision_dashboard_auth(db_path)

    assert second_result is None
    assert verify_owner_token(db_path, original_token)


def test_invalid_owner_tokens_are_rejected(tmp_path):
    db_path = tmp_path / "cosigner.db"
    token = provision_dashboard_auth(db_path)

    assert not verify_owner_token(db_path, "incorrect-token")
    assert not verify_owner_token(db_path, "")
    assert not verify_owner_token(db_path, None)
    assert verify_owner_token(db_path, token)


def test_session_secret_persists_across_calls(tmp_path):
    db_path = tmp_path / "cosigner.db"
    provision_dashboard_auth(db_path)

    first = get_session_secret(db_path)
    second = get_session_secret(db_path)

    assert len(first) >= 64
    assert first == second


def test_missing_auth_record_blocks_credential_regeneration(tmp_path):
    db_path = tmp_path / "cosigner.db"
    provision_dashboard_auth(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            "DELETE FROM dashboard_auth WHERE singleton_id = 1"
        )

    with pytest.raises(
        DashboardAuthError,
        match="Refusing automatic credential regeneration",
    ):
        provision_dashboard_auth(db_path)


def test_missing_session_secret_fails_closed(tmp_path):
    db_path = tmp_path / "cosigner.db"
    provision_dashboard_auth(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            """
            UPDATE dashboard_auth
            SET session_secret = ''
            WHERE singleton_id = 1
            """
        )

    with pytest.raises(
        DashboardAuthError,
        match="session-signing secret is unavailable",
    ):
        get_session_secret(db_path)


def test_missing_auth_table_fails_closed_for_verification(tmp_path):
    db_path = tmp_path / "cosigner.db"

    with get_connection(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE unrelated (
                id INTEGER PRIMARY KEY
            )
            """
        )

    assert not verify_owner_token(db_path, "some-token")


def test_missing_auth_table_fails_closed_for_session_secret(tmp_path):
    db_path = tmp_path / "cosigner.db"

    with get_connection(db_path) as connection:
        connection.execute(
            """
            CREATE TABLE unrelated (
                id INTEGER PRIMARY KEY
            )
            """
        )

    with pytest.raises(DashboardAuthError):
        get_session_secret(db_path)
def test_deleted_auth_table_blocks_credential_regeneration(tmp_path):
    db_path = tmp_path / "cosigner.db"

    original_token = provision_dashboard_auth(db_path)

    with get_connection(db_path) as connection:
        connection.execute("DROP TABLE dashboard_auth")

    with pytest.raises(
        DashboardAuthError,
        match="table is missing after initial provisioning",
    ):
        provision_dashboard_auth(db_path)

    assert not verify_owner_token(db_path, original_token)


def test_provisioning_marker_is_persisted(tmp_path):
    db_path = tmp_path / "cosigner.db"

    provision_dashboard_auth(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            """
            SELECT metadata_value
            FROM app_metadata
            WHERE metadata_key = 'dashboard_auth_provisioned'
            """
        ).fetchone()

    assert row["metadata_value"] == "1"
