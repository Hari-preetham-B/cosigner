"""Tests for the persistent payment dispatch kill switch."""

import pytest

from cosigner.safety.kill_switch import (
    KillSwitchError,
    get_kill_switch_status,
    halt,
    reset_kill_switch,
)


def test_new_database_starts_running(tmp_path):
    status = get_kill_switch_status(tmp_path / "cosigner.db")
    assert status["state"] == "RUNNING"
    assert status["reason"] is None
    assert status["halted_at"] is None


def test_halt_persists_across_database_reopening(tmp_path):
    db_path = tmp_path / "cosigner.db"
    result = halt(db_path, "Operator emergency stop")

    assert result["state"] == "HALTED"
    assert result["reason"] == "Operator emergency stop"
    assert result["halted_at"] is not None

    reopened = get_kill_switch_status(db_path)
    assert reopened["state"] == "HALTED"
    assert reopened["reason"] == "Operator emergency stop"


def test_repeated_halt_preserves_original_halt_timestamp(tmp_path):
    db_path = tmp_path / "cosigner.db"
    first = halt(db_path, "First reason")
    second = halt(db_path, "Updated reason")

    assert second["state"] == "HALTED"
    assert second["reason"] == "Updated reason"
    assert second["halted_at"] == first["halted_at"]


def test_halt_requires_a_reason(tmp_path):
    with pytest.raises(ValueError, match="non-empty"):
        halt(tmp_path / "cosigner.db", "  ")


def test_halt_reason_has_length_limit(tmp_path):
    with pytest.raises(ValueError, match="500"):
        halt(tmp_path / "cosigner.db", "x" * 501)


def test_reset_requires_explicit_owner_confirmation(tmp_path):
    db_path = tmp_path / "cosigner.db"
    halt(db_path, "Emergency stop")

    with pytest.raises(KillSwitchError, match="owner confirmation"):
        reset_kill_switch(db_path)

    assert get_kill_switch_status(db_path)["state"] == "HALTED"


def test_owner_confirmed_reset_returns_to_running(tmp_path):
    db_path = tmp_path / "cosigner.db"
    halt(db_path, "Emergency stop")

    result = reset_kill_switch(db_path, owner_confirmed=True)

    assert result["state"] == "RUNNING"
    assert result["reason"] is None
    assert result["halted_at"] is None


def test_reset_is_persistent(tmp_path):
    db_path = tmp_path / "cosigner.db"
    halt(db_path, "Emergency stop")
    reset_kill_switch(db_path, owner_confirmed=True)

    assert get_kill_switch_status(db_path)["state"] == "RUNNING"



def test_missing_kill_switch_row_is_not_recreated(tmp_path):
    from cosigner.storage.database import get_connection, initialize_database

    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM kill_switch WHERE singleton_id = 1")

    initialize_database(db_path)

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT singleton_id FROM kill_switch WHERE singleton_id = 1"
        ).fetchone()

    assert row is None

    with pytest.raises(KillSwitchError, match="state is missing"):
        get_kill_switch_status(db_path)


def test_halt_does_not_recreate_missing_kill_switch_row(tmp_path):
    from cosigner.storage.database import get_connection, initialize_database

    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM kill_switch WHERE singleton_id = 1")

    with pytest.raises(KillSwitchError, match="state is missing"):
        halt(db_path, "Emergency stop")

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT singleton_id FROM kill_switch WHERE singleton_id = 1"
        ).fetchone()

    assert row is None


def test_reset_does_not_recreate_missing_kill_switch_row(tmp_path):
    from cosigner.storage.database import get_connection, initialize_database

    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute("DELETE FROM kill_switch WHERE singleton_id = 1")

    with pytest.raises(KillSwitchError, match="state is missing"):
        reset_kill_switch(db_path, owner_confirmed=True)

    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT singleton_id FROM kill_switch WHERE singleton_id = 1"
        ).fetchone()

    assert row is None



def test_kill_switch_transitions_are_audited_without_false_transitions(tmp_path):
    from cosigner.storage.audit import verify_audit_chain
    from cosigner.storage.database import get_connection

    db_path = tmp_path / "kill-switch-audit.db"

    halt(db_path, "First emergency")
    halt(db_path, "Updated emergency")
    reset_kill_switch(db_path, owner_confirmed=True)
    reset_kill_switch(db_path, owner_confirmed=True)

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 2

    with get_connection(db_path) as connection:
        events = connection.execute(
            """
            SELECT event_type, previous_state, new_state
            FROM audit_events
            ORDER BY sequence
            """
        ).fetchall()

    assert [
        (row["event_type"], row["previous_state"], row["new_state"])
        for row in events
    ] == [
        ("KILL_SWITCH_HALTED", "RUNNING", "HALTED"),
        ("KILL_SWITCH_RESET", "HALTED", "RUNNING"),
    ]


def test_halt_rolls_back_when_audit_append_fails(tmp_path, monkeypatch):
    import cosigner.safety.kill_switch as kill_switch_module

    from cosigner.storage.database import initialize_database

    db_path = tmp_path / "halt-audit-failure.db"
    initialize_database(db_path)

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(kill_switch_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        halt(db_path, "Emergency stop")

    assert get_kill_switch_status(db_path)["state"] == "RUNNING"


def test_reset_rolls_back_when_audit_append_fails(tmp_path, monkeypatch):
    import cosigner.safety.kill_switch as kill_switch_module

    db_path = tmp_path / "reset-audit-failure.db"
    halt(db_path, "Emergency stop")

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(kill_switch_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        reset_kill_switch(db_path, owner_confirmed=True)

    assert get_kill_switch_status(db_path)["state"] == "HALTED"
