"""Persistent, fail-closed payment dispatch kill switch."""

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from cosigner.storage.database import get_connection, initialize_database
from cosigner.storage.audit import append_event


class KillSwitchError(RuntimeError):
    """Raised when a kill-switch operation is invalid or unavailable."""


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _initialize_only_for_new_database(db_path: str | Path) -> None:
    """Initialize a first-run database, never repair an existing one."""

    if not Path(db_path).exists():
        initialize_database(db_path)


def _read_status(connection: sqlite3.Connection) -> dict:
    try:
        row = connection.execute(
            """
            SELECT state, reason, halted_at, updated_at
            FROM kill_switch
            WHERE singleton_id = 1
            """
        ).fetchone()
    except sqlite3.OperationalError as exc:
        raise KillSwitchError(
            "Kill-switch state is unavailable. Payment dispatch is blocked."
        ) from exc

    if row is None:
        raise KillSwitchError(
            "Kill-switch state is missing. Payment dispatch is blocked."
        )

    return dict(row)


def get_kill_switch_status(db_path: str | Path) -> dict:
    """Read persisted state without repairing existing security tables."""

    _initialize_only_for_new_database(db_path)

    try:
        with get_connection(db_path) as connection:
            return _read_status(connection)
    except sqlite3.OperationalError as exc:
        raise KillSwitchError(
            "Kill-switch state is unavailable. Payment dispatch is blocked."
        ) from exc


def halt(db_path: str | Path, reason: str) -> dict:
    """Persist HALTED state without recreating missing security state."""

    if not isinstance(reason, str) or not reason.strip():
        raise ValueError("A non-empty halt reason is required.")

    reason = reason.strip()
    if len(reason) > 500:
        raise ValueError("Halt reason must not exceed 500 characters.")

    _initialize_only_for_new_database(db_path)
    now = _utc_now()

    try:
        with get_connection(db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")

            previous_state = _read_status(connection)["state"]

            try:
                updated = connection.execute(
                    """
                    UPDATE kill_switch
                    SET state = 'HALTED',
                        reason = ?,
                        halted_at = COALESCE(halted_at, ?),
                        updated_at = ?
                    WHERE singleton_id = 1
                    """,
                    (reason, now, now),
                )
            except sqlite3.OperationalError as exc:
                raise KillSwitchError(
                    "Kill-switch state is unavailable. "
                    "Payment dispatch remains blocked."
                ) from exc

            if updated.rowcount != 1:
                raise KillSwitchError("Kill-switch state is missing.")

            if previous_state != "HALTED":
                append_event(
                    connection,
                    db_path,
                    entity_type="kill_switch",
                    entity_id="GLOBAL",
                    event_type="KILL_SWITCH_HALTED",
                    previous_state=previous_state,
                    new_state="HALTED",
                    payload={"reason": reason},
                )

            return _read_status(connection)

    except sqlite3.OperationalError as exc:
        raise KillSwitchError(
            "Kill-switch state is unavailable. Payment dispatch remains blocked."
        ) from exc


def reset_kill_switch(
    db_path: str | Path,
    *,
    owner_confirmed: bool = False,
) -> dict:
    """Return to RUNNING only after explicit owner confirmation."""

    if owner_confirmed is not True:
        raise KillSwitchError(
            "Explicit owner confirmation is required to reset the kill switch."
        )

    _initialize_only_for_new_database(db_path)
    now = _utc_now()

    try:
        with get_connection(db_path) as connection:
            connection.execute("BEGIN IMMEDIATE")

            previous_state = _read_status(connection)["state"]

            try:
                updated = connection.execute(
                    """
                    UPDATE kill_switch
                    SET state = 'RUNNING',
                        reason = NULL,
                        halted_at = NULL,
                        updated_at = ?
                    WHERE singleton_id = 1
                    """,
                    (now,),
                )
            except sqlite3.OperationalError as exc:
                raise KillSwitchError(
                    "Kill-switch state is unavailable. "
                    "Payment dispatch remains blocked."
                ) from exc

            if updated.rowcount != 1:
                raise KillSwitchError("Kill-switch state is missing.")

            if previous_state != "RUNNING":
                append_event(
                    connection,
                    db_path,
                    entity_type="kill_switch",
                    entity_id="GLOBAL",
                    event_type="KILL_SWITCH_RESET",
                    previous_state=previous_state,
                    new_state="RUNNING",
                    payload={"owner_confirmed": True},
                )

            return _read_status(connection)

    except sqlite3.OperationalError as exc:
        raise KillSwitchError(
            "Kill-switch state is unavailable. Payment dispatch remains blocked."
        ) from exc
