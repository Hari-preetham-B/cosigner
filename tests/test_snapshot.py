"""Tests for immutable source snapshot acquisition."""

import time
import pytest

from cosigner.ingestion.snapshot import (
    SnapshotAcquisitionError,
    acquire_source_snapshot,
)


def test_acquire_snapshot_success(tmp_path):
    sample_file = tmp_path / "sample.eml"
    sample_file.write_bytes(b"From: billing@power.example\r\n\r\nBill content")

    snapshot = acquire_source_snapshot(sample_file)

    assert snapshot.source_id == "sample.eml"
    assert snapshot.content == b"From: billing@power.example\r\n\r\nBill content"
    assert len(snapshot.content_sha256) == 64
    assert snapshot.original_path == sample_file


def test_acquire_snapshot_missing_file():
    with pytest.raises(SnapshotAcquisitionError, match="not found"):
        acquire_source_snapshot("non_existent_file.xyz")
