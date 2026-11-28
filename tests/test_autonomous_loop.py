"""Tests for the autonomous processing loop.

Covers:
- Basic inbox scanning and processing
- Content-hash deduplication
- Kill switch stop outcomes
- Budget enforcement
- Graceful shutdown
- Error isolation
- Mixed input processing (8+ files test)
- Payment boundary invariant proof
"""

import inspect
import os
import textwrap
from pathlib import Path
from threading import Event

import pytest

from cosigner.loop.processor import (
    LoopStopReason,
    _scan_inbox,
    run_once,
    run_watch,
)
from cosigner.models import LoopConfig
from cosigner.safety.kill_switch import halt, reset_kill_switch
from cosigner.storage.database import initialize_database


@pytest.fixture
def inbox(tmp_path: Path) -> Path:
    """Create a temp inbox directory."""
    inbox = tmp_path / "inbox"
    inbox.mkdir()
    return inbox


@pytest.fixture
def db_path(tmp_path: Path) -> Path:
    """Create and initialize a temp database."""
    db = tmp_path / "test.db"
    initialize_database(db)
    return db


def _write_eml(inbox: Path, name: str, content: str | None = None) -> Path:
    """Create a minimal .eml file in the inbox."""
    eml = inbox / name
    if content is None:
        content = (
            f"From: test@example.com\n"
            f"Subject: Test {name}\n\n"
            f"Body of {name}\n"
        )
    eml.write_text(content, encoding="utf-8")
    return eml


def _write_txt(inbox: Path, name: str, content: str) -> Path:
    """Create a .txt file in the inbox."""
    txt = inbox / name
    txt.write_text(content, encoding="utf-8")
    return txt


def test_scan_inbox_empty(inbox: Path):
    """Empty inbox returns empty list."""
    assert _scan_inbox(inbox) == []


def test_scan_inbox_filters_unsupported(inbox: Path):
    """Only supported extensions are returned."""
    _write_eml(inbox, "bill.eml")
    (inbox / "photo.jpg").write_bytes(b"jpeg")
    (inbox / "binary.exe").write_bytes(b"MZ")
    _write_txt(inbox, "notes.txt", "hello")

    result = _scan_inbox(inbox)
    names = [f.name for f in result]
    assert "bill.eml" in names
    assert "notes.txt" in names
    assert "photo.jpg" not in names
    assert "binary.exe" not in names


def test_run_once_empty_inbox(inbox: Path, db_path: Path):
    """Empty inbox completes with zero items."""
    config = LoopConfig(inbox_path=inbox)
    result = run_once(config, db_path)

    assert result.status == "COMPLETED"
    assert result.discovered == 0
    assert result.processed == 0
    assert result.stop_reason == LoopStopReason.COMPLETED


def test_run_once_processes_files(inbox: Path, db_path: Path):
    """Files in inbox are discovered and processed."""
    _write_eml(inbox, "bill1.eml")
    _write_txt(inbox, "note1.txt", "Doctor appointment Monday 9am")

    config = LoopConfig(inbox_path=inbox)
    result = run_once(config, db_path)

    assert result.status == "COMPLETED"
    assert result.discovered == 2
    assert result.processed == 2
    assert len(result.item_results) == 2


def test_run_once_deduplication(inbox: Path, db_path: Path):
    """Same content is not processed twice."""
    _write_eml(inbox, "bill1.eml")
    _write_eml(inbox, "bill2.eml")  # identical content

    config = LoopConfig(inbox_path=inbox)
    seen: set[str] = set()

    result1 = run_once(config, db_path, seen_hashes=seen)
    assert result1.processed == 2

    # Second run with same files - should deduplicate
    result2 = run_once(config, db_path, seen_hashes=seen)
    assert result2.skipped == 2
    assert result2.processed == 0


def test_run_once_budget_items(inbox: Path, db_path: Path):
    """Item budget stops processing."""
    for i in range(5):
        _write_txt(inbox, f"file_{i}.txt", f"Content {i} unique {i}")

    config = LoopConfig(inbox_path=inbox, max_items_per_run=3)
    result = run_once(config, db_path)

    assert result.processed <= 3
    assert result.stop_reason == LoopStopReason.BUDGET_EXHAUSTED


def test_run_once_kill_switch_halted(inbox: Path, db_path: Path):
    """Kill switch in HALTED state stops the loop."""
    _write_eml(inbox, "bill.eml")
    halt(db_path, "test halt")

    config = LoopConfig(inbox_path=inbox)
    result = run_once(config, db_path)

    assert result.status == "STOPPED"
    assert result.stop_reason == LoopStopReason.STOP_KILL_SWITCH
    assert result.processed == 0


def test_run_once_graceful_shutdown(inbox: Path, db_path: Path):
    """Setting stop_event causes graceful shutdown."""
    for i in range(10):
        _write_txt(inbox, f"file_{i}.txt", f"Content unique {i}")

    stop = Event()
    stop.set()  # Signal before run

    config = LoopConfig(inbox_path=inbox)
    result = run_once(config, db_path, stop_event=stop)

    assert result.status == "STOPPED"
    assert result.stop_reason == LoopStopReason.GRACEFUL_SHUTDOWN


def test_run_once_mixed_inputs(inbox: Path, db_path: Path):
    """Process 8+ mixed-format files successfully."""
    _write_eml(inbox, "bill.eml",
        "From: test@example.com\nSubject: Bill\n\nPlease pay $50")
    _write_txt(inbox, "notes.txt", "Doctor appointment Monday 9am")
    _write_txt(inbox, "memo.txt", "Reminder: renew insurance by Dec 15")
    (inbox / "data.csv").write_text("id,amount\n1,50.00\n2,75.50", encoding="utf-8")
    (inbox / "report.json").write_text('{"type": "monthly", "total": 125.50}', encoding="utf-8")
    (inbox / "readme.md").write_text("# Monthly Summary\n\nAll bills paid.", encoding="utf-8")
    (inbox / "page.html").write_text("<html><body><p>Your account balance</p></body></html>", encoding="utf-8")
    _write_eml(inbox, "newsletter.eml",
        "From: news@example.com\nSubject: Newsletter\n\nMonthly update")

    config = LoopConfig(inbox_path=inbox)
    result = run_once(config, db_path)

    assert result.discovered >= 8
    assert result.processed >= 8
    assert result.failed == 0
    assert result.status == "COMPLETED"


def test_run_watch_stops_on_signal(inbox: Path, db_path: Path):
    """Watch mode stops when stop_event is set."""
    _write_txt(inbox, "note.txt", "Some content")

    stop = Event()
    config = LoopConfig(inbox_path=inbox, poll_interval_seconds=0.1)

    # Set stop after a brief delay
    import threading
    threading.Timer(0.3, stop.set).start()

    result = run_watch(config, db_path, stop, )

    assert result.stop_reason == LoopStopReason.GRACEFUL_SHUTDOWN
    assert result.processed >= 1


def test_run_watch_stops_on_kill_switch(inbox: Path, db_path: Path):
    """Watch mode stops when kill switch is halted mid-run."""
    _write_txt(inbox, "note.txt", "Some content")

    stop = Event()
    config = LoopConfig(inbox_path=inbox, poll_interval_seconds=0.1)

    # Halt kill switch after first run
    import threading
    def halt_later():
        import time
        time.sleep(0.2)
        halt(db_path, "test halt during watch")
    threading.Thread(target=halt_later, daemon=True).start()

    result = run_watch(config, db_path, stop)

    assert result.stop_reason == LoopStopReason.STOP_KILL_SWITCH


def test_loop_never_touches_payment_gateway():
    """PROOF: The autonomous loop source code never references payment gateway functions.

    This is a static analysis test proving the absolute payment boundary invariant.
    """
    import cosigner.loop.processor as loop_module
    source = inspect.getsource(loop_module)

    forbidden_tokens = [
        "prepare_payment",
        "issue_approval",
        "submit_approved_payment",
        "consume_approval",
        "ToolGateway",
        "PaymentClient",
        "effect_ledger",
        "approval_store",
        "payment_sandbox",
    ]

    for token in forbidden_tokens:
        assert token not in source, (
            f"PAYMENT BOUNDARY VIOLATION: '{token}' found in autonomous loop source code"
        )
