"""Autonomous processing loop for the Cosigner agent.

Implements inbox scanning, content-hash deduplication, budget enforcement,
five mandatory STOP outcomes, graceful shutdown, and error isolation.

The loop NEVER issues, consumes, or executes payment approvals.
"""

import hashlib
import logging
import os
import time
import uuid
from pathlib import Path
from threading import Event
from typing import Any

from cosigner.ingestion.snapshot import acquire_source_snapshot, SnapshotError
from cosigner.models import (
    ExtractionMode,
    LoopConfig,
    LoopItemResult,
    LoopRunResult,
)
from cosigner.pipeline.assessment import assess_source
from cosigner.safety.kill_switch import KillSwitchError, get_kill_switch_status
from cosigner.storage.audit import AuditError, verify_audit_chain, append_event
from cosigner.storage.database import get_connection, initialize_database

logger = logging.getLogger(__name__)

# Supported file extensions for inbox scanning
SUPPORTED_EXTENSIONS = {".eml", ".html", ".htm", ".csv", ".txt", ".md", ".json"}


class LoopStopReason:
    """Mandatory STOP outcomes per G4 contract."""

    COMPLETED = "COMPLETED"
    BUDGET_EXHAUSTED = "BUDGET_EXHAUSTED"
    STOP_KILL_SWITCH = "STOP_KILL_SWITCH"
    STOP_KILL_SWITCH_UNAVAILABLE = "STOP_KILL_SWITCH_UNAVAILABLE"
    STOP_AUDIT_VERIFICATION = "STOP_AUDIT_VERIFICATION"
    STOP_AUDIT_FAILURE = "STOP_AUDIT_FAILURE"
    STOP_DATABASE_FAILURE = "STOP_DATABASE_FAILURE"
    GRACEFUL_SHUTDOWN = "GRACEFUL_SHUTDOWN"


def _scan_inbox(inbox_path: Path) -> list[Path]:
    """Scan inbox directory for supported files, sorted for determinism."""
    if not inbox_path.is_dir():
        return []
    files = []
    for entry in inbox_path.iterdir():
        if entry.is_file() and entry.suffix.lower() in SUPPORTED_EXTENSIONS:
            files.append(entry)
    return sorted(files)


def _content_hash(file_path: Path) -> str:
    """Compute SHA-256 of file content for deduplication."""
    h = hashlib.sha256()
    with open(file_path, "rb") as f:
        while chunk := f.read(8192):
            h.update(chunk)
    return h.hexdigest()


def _check_kill_switch(db_path: Path) -> tuple[bool, str | None]:
    """Check kill switch state. Returns (is_running, stop_reason)."""
    try:
        status = get_kill_switch_status(db_path)
    except KillSwitchError:
        return False, LoopStopReason.STOP_KILL_SWITCH_UNAVAILABLE

    if status["state"] != "RUNNING":
        return False, LoopStopReason.STOP_KILL_SWITCH

    return True, None


def _verify_audit_chain_startup(db_path: Path) -> tuple[bool, str | None]:
    """Verify audit chain at startup. Returns (ok, stop_reason)."""
    try:
        verify_audit_chain(db_path)
        return True, None
    except AuditError:
        return False, LoopStopReason.STOP_AUDIT_VERIFICATION
    except Exception:
        return False, LoopStopReason.STOP_AUDIT_FAILURE


def run_once(
    config: LoopConfig,
    db_path: Path,
    extraction_mode: ExtractionMode = ExtractionMode.RULES_ONLY,
    seen_hashes: set[str] | None = None,
    stop_event: Event | None = None,
) -> LoopRunResult:
    """Execute a single sweep of the inbox.

    Returns a LoopRunResult with the aggregated outcome.

    INVARIANT: This function NEVER issues, consumes, or executes payment approvals.
    It NEVER calls ToolGateway.prepare_payment, issue_approval, or submit_approved_payment.
    """
    run_id = uuid.uuid4().hex[:12]
    seen = seen_hashes if seen_hashes is not None else set()
    item_results: list[LoopItemResult] = []
    error_count = 0

    # 1. Initialize database
    try:
        initialize_database(db_path)
    except Exception as exc:
        logger.error("Database initialization failed: %s", exc)
        return LoopRunResult(
            run_id=run_id,
            status="STOPPED",
            stop_reason=LoopStopReason.STOP_DATABASE_FAILURE,
        )

    # 2. Check kill switch
    ks_ok, ks_stop = _check_kill_switch(db_path)
    if not ks_ok:
        return LoopRunResult(
            run_id=run_id,
            status="STOPPED",
            stop_reason=ks_stop,
        )

    # 3. Verify audit chain
    audit_ok, audit_stop = _verify_audit_chain_startup(db_path)
    if not audit_ok:
        return LoopRunResult(
            run_id=run_id,
            status="STOPPED",
            stop_reason=audit_stop,
        )

    # 4. Scan inbox
    files = _scan_inbox(config.inbox_path)
    discovered = len(files)
    processed = 0
    skipped = 0
    failed = 0
    review_required = 0

    for file_path in files:
        # Graceful shutdown check
        if stop_event and stop_event.is_set():
            return LoopRunResult(
                run_id=run_id,
                status="STOPPED",
                discovered=discovered,
                processed=processed,
                skipped=skipped,
                failed=failed,
                review_required=review_required,
                stop_reason=LoopStopReason.GRACEFUL_SHUTDOWN,
                item_results=item_results,
            )

        # Budget enforcement: items
        if processed >= config.max_items_per_run:
            return LoopRunResult(
                run_id=run_id,
                status="STOPPED",
                discovered=discovered,
                processed=processed,
                skipped=skipped,
                failed=failed,
                review_required=review_required,
                stop_reason=LoopStopReason.BUDGET_EXHAUSTED,
                item_results=item_results,
            )

        # Budget enforcement: errors
        if error_count >= config.max_errors_per_run:
            return LoopRunResult(
                run_id=run_id,
                status="STOPPED",
                discovered=discovered,
                processed=processed,
                skipped=skipped,
                failed=failed,
                review_required=review_required,
                stop_reason=LoopStopReason.BUDGET_EXHAUSTED,
                item_results=item_results,
            )

        # Content-hash deduplication
        try:
            file_hash = _content_hash(file_path)
        except Exception as exc:
            logger.warning("Cannot hash %s: %s", file_path, exc)
            error_count += 1
            failed += 1
            item_results.append(LoopItemResult(
                source_id=file_path.name,
                content_hash="0" * 64,
                status="FAILED",
                reason_codes=[f"HASH_ERROR: {exc}"],
            ))
            continue

        source_version = (file_path.name, file_hash)
        if file_hash in seen:
            skipped += 1
            item_results.append(LoopItemResult(
                source_id=file_path.name,
                content_hash=file_hash,
                status="SKIPPED_DUPLICATE",
                reason_codes=["CONTENT_HASH_DUPLICATE"],
            ))
            continue

        # Re-check kill switch between items
        ks_ok, ks_stop = _check_kill_switch(db_path)
        if not ks_ok:
            return LoopRunResult(
                run_id=run_id,
                status="STOPPED",
                discovered=discovered,
                processed=processed,
                skipped=skipped,
                failed=failed,
                review_required=review_required,
                stop_reason=ks_stop,
                item_results=item_results,
            )

        # Process the item
        try:
            snapshot = acquire_source_snapshot(file_path)
            assessment = assess_source(
                snapshot,
                db_path=db_path,
                extraction_mode=extraction_mode,
            )

            seen.add(file_hash)
            processed += 1

            status = assessment.assessment_status
            if status == "REVIEW_REQUIRED":
                review_required += 1

            item_results.append(LoopItemResult(
                source_id=file_path.name,
                content_hash=file_hash,
                status=status,
                reason_codes=list(assessment.reason_codes),
                assessment_id=assessment.item_id,
            ))

        except Exception as exc:
            logger.error("Processing failed for %s: %s", file_path, exc)
            error_count += 1
            failed += 1
            item_results.append(LoopItemResult(
                source_id=file_path.name,
                content_hash=file_hash,
                status="FAILED",
                reason_codes=[f"{type(exc).__name__}: {exc}"],
            ))

    return LoopRunResult(
        run_id=run_id,
        status="COMPLETED",
        discovered=discovered,
        processed=processed,
        skipped=skipped,
        failed=failed,
        review_required=review_required,
        stop_reason=LoopStopReason.COMPLETED,
        item_results=item_results,
    )


def run_watch(
    config: LoopConfig,
    db_path: Path,
    stop_event: Event,
    extraction_mode: ExtractionMode = ExtractionMode.RULES_ONLY,
) -> LoopRunResult:
    """Run the loop in watch mode, polling at config.poll_interval_seconds.

    Returns the aggregate result when stop_event is set or a mandatory stop occurs.

    INVARIANT: This function NEVER issues, consumes, or executes payment approvals.
    """
    seen_hashes: set[str] = set()
    total_discovered = 0
    total_processed = 0
    total_skipped = 0
    total_failed = 0
    total_review_required = 0
    all_items: list[LoopItemResult] = []
    run_id = uuid.uuid4().hex[:12]

    while not stop_event.is_set():
        result = run_once(
            config=config,
            db_path=db_path,
            extraction_mode=extraction_mode,
            seen_hashes=seen_hashes,
            stop_event=stop_event,
        )

        total_discovered += result.discovered
        total_processed += result.processed
        total_skipped += result.skipped
        total_failed += result.failed
        total_review_required += result.review_required
        all_items.extend(result.item_results)

        # Mandatory stops propagate upward
        if result.stop_reason in {
            LoopStopReason.STOP_KILL_SWITCH,
            LoopStopReason.STOP_KILL_SWITCH_UNAVAILABLE,
            LoopStopReason.STOP_AUDIT_VERIFICATION,
            LoopStopReason.STOP_AUDIT_FAILURE,
            LoopStopReason.STOP_DATABASE_FAILURE,
        }:
            return LoopRunResult(
                run_id=run_id,
                status="STOPPED",
                discovered=total_discovered,
                processed=total_processed,
                skipped=total_skipped,
                failed=total_failed,
                review_required=total_review_required,
                stop_reason=result.stop_reason,
                item_results=all_items,
            )

        # Wait before next poll
        stop_event.wait(config.poll_interval_seconds)

    return LoopRunResult(
        run_id=run_id,
        status="STOPPED",
        discovered=total_discovered,
        processed=total_processed,
        skipped=total_skipped,
        failed=total_failed,
        review_required=total_review_required,
        stop_reason=LoopStopReason.GRACEFUL_SHUTDOWN,
        item_results=all_items,
    )
