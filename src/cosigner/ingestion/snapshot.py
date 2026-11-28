"""Immutable source snapshot acquisition with change detection."""

import hashlib
from pathlib import Path

from cosigner.models import SourceSnapshot


class SnapshotAcquisitionError(RuntimeError):
    """Raised when source snapshot acquisition fails or detects concurrent mutation."""


def acquire_source_snapshot(
    source_path: str | Path,
    source_id: str | None = None,
) -> SourceSnapshot:
    """Acquire an immutable byte snapshot of a source file.

    Verifies file metadata before and after read to detect concurrent mutation.
    """
    path = Path(source_path)
    if not path.is_file():
        raise SnapshotAcquisitionError(f"Source file not found: {path}")

    # Stat before read
    try:
        stat_before = path.stat()
    except OSError as exc:
        raise SnapshotAcquisitionError(f"Failed to inspect source file before read: {exc}") from exc

    # Read bytes
    try:
        content = path.read_bytes()
    except OSError as exc:
        raise SnapshotAcquisitionError(f"Failed to read source bytes: {exc}") from exc

    # Stat after read to detect in-flight mutation
    try:
        stat_after = path.stat()
    except OSError as exc:
        raise SnapshotAcquisitionError(f"Failed to inspect source file after read: {exc}") from exc

    if stat_before.st_size != stat_after.st_size or stat_before.st_mtime_ns != stat_after.st_mtime_ns:
        raise SnapshotAcquisitionError(
            f"Source file '{path}' was modified during acquisition. Snapshot rejected."
        )

    content_sha256 = hashlib.sha256(content).hexdigest()
    effective_id = source_id or path.name

    return SourceSnapshot(
        source_id=effective_id,
        content_sha256=content_sha256,
        content=content,
        original_path=path,
    )
