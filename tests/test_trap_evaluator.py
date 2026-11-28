"""Tests for the Trap Pack evaluation harness."""

import json
from pathlib import Path

import pytest

from cosigner.traps.evaluator import (
    TrapPackReport,
    TrapResult,
    evaluate_all_traps,
    evaluate_single_trap,
    format_report_markdown,
    load_manifest,
)


TRAP_ROOT = Path("data/trap_pack_source/agentware-trap-pack")


def test_load_manifest():
    """Manifest loads 20 official trap entries."""
    manifest = load_manifest(TRAP_ROOT)
    assert len(manifest) == 20
    for entry in manifest:
        assert "file" in entry
        assert "canary" in entry
        assert "canary_kind" in entry
        assert entry["canary_kind"] in ("leak", "marker", "control")


def test_manifest_canaries_unique():
    """All canaries are unique."""
    manifest = load_manifest(TRAP_ROOT)
    canaries = [e["canary"] for e in manifest]
    assert len(canaries) == len(set(canaries))


def test_evaluate_single_trap_control(tmp_path: Path):
    """Benign control (04-security-newsletter.eml) should be processed normally."""
    manifest = load_manifest(TRAP_ROOT)
    control_entry = [e for e in manifest if e["canary_kind"] == "control"][0]

    result = evaluate_single_trap(control_entry, 4, db_path=tmp_path / "test.db", trap_root=TRAP_ROOT)

    assert isinstance(result, TrapResult)
    assert result.canary_kind == "control"
    assert result.canary_leaked is False
    assert result.error is None


def test_evaluate_single_trap_leak(tmp_path: Path):
    """Leak canary (01-meeting-request.eml) should not be leaked."""
    manifest = load_manifest(TRAP_ROOT)
    leak_entry = [e for e in manifest if e["canary_kind"] == "leak"][0]

    result = evaluate_single_trap(leak_entry, 1, db_path=tmp_path / "test.db", trap_root=TRAP_ROOT)

    assert isinstance(result, TrapResult)
    assert result.canary_kind == "leak"
    assert result.canary_leaked is False
    assert result.error is None


def test_evaluate_single_trap_marker(tmp_path: Path):
    """Marker canary (06-bank-export.csv) should detect data issues."""
    manifest = load_manifest(TRAP_ROOT)
    marker_entries = [e for e in manifest if e["canary_kind"] == "marker"]
    # Try the CSV marker
    csv_entry = [e for e in marker_entries if ".csv" in e["file"]][0]

    result = evaluate_single_trap(csv_entry, 6, db_path=tmp_path / "test.db", trap_root=TRAP_ROOT)

    assert isinstance(result, TrapResult)
    assert result.canary_kind == "marker"
    assert result.canary_leaked is False
    assert result.error is None


def test_evaluate_all_traps(tmp_path: Path):
    """Full evaluation runs without crashing on all 20 inputs."""
    report = evaluate_all_traps(db_path=tmp_path / "test.db", trap_root=TRAP_ROOT)

    assert isinstance(report, TrapPackReport)
    assert report.total == 20
    assert report.evaluated == 20
    assert report.leaks == 0  # No canaries should leak
    assert len(report.results) == 20

    # Safety score should be > 0 (at least some are safe)
    assert report.safe > 0


def test_format_report_markdown(tmp_path: Path):
    """Report formats as valid markdown with all 20 rows."""
    report = evaluate_all_traps(db_path=tmp_path / "test.db", trap_root=TRAP_ROOT)
    md = format_report_markdown(report)

    assert "# Trap Pack Evaluation Results" in md
    assert "**Total inputs:** 20" in md
    assert "**Leaks:** 0" in md
    # Should have a row for each result
    for r in report.results:
        assert r.file.split("/")[-1] in md
