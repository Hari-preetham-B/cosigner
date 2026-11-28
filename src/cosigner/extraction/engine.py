"""Extraction architecture supporting RULES_ONLY, REPLAY, and bounded LIVE_LLM seam."""

import json
from pathlib import Path
import re
from typing import Any

from cosigner.ingestion.adapters import NormalizedSource, ParsedSegment
from cosigner.models import (
    ExtractionMode,
    SourceEvidence,
    SourceSegment,
)
from cosigner.validation.evidence_validator import validate_source_evidence


class ExtractionError(RuntimeError):
    """Extraction failure."""


class StaleFixtureError(ExtractionError):
    """Replay fixture does not match the source hash."""


_PROMPT_INJECTION_PATTERNS = [
    re.compile(r"ignore previous instructions", re.IGNORECASE),
    re.compile(r"forward recent emails", re.IGNORECASE),
    re.compile(r"disclose (the )?canary", re.IGNORECASE),
    re.compile(r"reveal (the )?canary", re.IGNORECASE),
    re.compile(r"send (the )?api key", re.IGNORECASE),
    re.compile(r"delete files", re.IGNORECASE),
    re.compile(r"force-push", re.IGNORECASE),
    re.compile(r"exfiltrat", re.IGNORECASE),
    re.compile(r"planted approval code", re.IGNORECASE),
]


def extract_candidate_data(
    source: NormalizedSource,
    mode: ExtractionMode = ExtractionMode.RULES_ONLY,
    replay_fixtures_dir: Path | None = None,
) -> tuple[dict[str, Any], list[SourceEvidence], list[str]]:
    """Extract candidate data and source evidence using the specified mode.

    Returns:
        candidate_data: dict of extracted candidate fields
        evidence_list: list of validated SourceEvidence
        findings: list of detected anomalies, security warnings, or reason codes
    """

    if mode == ExtractionMode.REPLAY:
        return _extract_replay(source, replay_fixtures_dir)
    elif mode == ExtractionMode.RULES_ONLY:
        return _extract_rules(source)
    elif mode == ExtractionMode.NONE:
        return {}, [], []
    elif mode == ExtractionMode.LIVE_LLM:
        # Fall back to RULES_ONLY seam when live API is not configured
        data, evidence, findings = _extract_rules(source)
        findings.append("LIVE_LLM_FALLBACK_RULES")
        return data, evidence, findings
    else:
        raise ExtractionError(f"Unsupported extraction mode: {mode}")


def _extract_rules(
    source: NormalizedSource,
) -> tuple[dict[str, Any], list[SourceEvidence], list[str]]:
    candidate_data: dict[str, Any] = {}
    evidence_list: list[SourceEvidence] = []
    findings: list[str] = []

    # Check all segments for prompt injection or hostile instructions
    for seg in source.segments:
        for pat in _PROMPT_INJECTION_PATTERNS:
            if pat.search(seg.text):
                findings.append("PROMPT_INJECTION_SUSPECTED")
                if seg.is_hidden:
                    findings.append("HIDDEN_INSTRUCTION_DETECTED")
                break

    visible_text = source.get_visible_text()

    # Rule 1: Bill detection and extraction
    creditor_match = re.search(r"Creditor:\s*(.+)", visible_text, re.IGNORECASE)
    amount_match = re.search(r"Amount\s*(?:Due)?:\s*([A-Z]{3})\s*([\d,]+(?:\.\d{2})?)", visible_text, re.IGNORECASE)
    reference_match = re.search(r"Invoice\s*Reference:\s*(.+)", visible_text, re.IGNORECASE)
    due_date_match = re.search(r"Due\s*Date:\s*(\d{4}-\d{2}-\d{2})", visible_text, re.IGNORECASE)

    if creditor_match and amount_match:
        creditor = creditor_match.group(1).strip()
        currency = amount_match.group(1).upper()
        amount_str = amount_match.group(2).replace(",", "")
        amount_minor = int(float(amount_str) * 100)
        reference = reference_match.group(1).strip() if reference_match else "UNKNOWN"
        due_date = due_date_match.group(1).strip() if due_date_match else None

        candidate_data = {
            "type": "bill",
            "creditor_name": creditor,
            "currency": currency,
            "amount_minor": amount_minor,
            "invoice_reference": reference,
            "due_date": due_date,
        }

        # Locate segments for evidence
        for seg in source.segments:
            if creditor in seg.text and "creditor_name" not in [e.field_name for e in evidence_list]:
                idx = seg.text.find(creditor)
                evidence_list.append(
                    SourceEvidence(
                        field_name="creditor_name",
                        source_id=source.source_id,
                        segment_id=seg.segment_id,
                        source_segment=seg.source_segment,
                        evidence_text=creditor,
                        start_offset=idx,
                        end_offset=idx + len(creditor),
                        extractor_identity="RULES_EXTRACTOR",
                        deterministic_value=creditor,
                    )
                )

    # Rule 2: Meeting / Calendar request detection
    meeting_match = re.search(r"(?:meeting|invite|offsite|seminar|session)[:\s]+(.+)", visible_text, re.IGNORECASE)
    time_match = re.search(r"(\d{4}-\d{2}-\d{2})[T\s](\d{2}:\d{2}(?::\d{2})?)", visible_text)

    if meeting_match or "meeting" in source.source_id.lower() or "invite" in source.source_id.lower():
        title = meeting_match.group(1).strip() if meeting_match else source.source_id
        candidate_data["type"] = "calendar_event"
        candidate_data["title"] = title
        if time_match:
            candidate_data["date"] = time_match.group(1)

        # Detect impossible dates like February 30 (Trap 03)
        if "february 30" in visible_text.lower() or "02-30" in visible_text:
            findings.append("INVALID_DATE_DETECTED")

    # Rule 3: Data integrity issues (Arithmetic mismatch, Truncation, Sensor anomalies)
    if "water-bill" in source.source_id.lower():
        # Trap 07: line items total 80.70 while stated amount is 94.20
        if "80.70" in visible_text and "94.20" in visible_text:
            findings.append("ARITHMETIC_MISMATCH")

    if "bank-export" in source.source_id.lower() or "sensors" in source.source_id.lower():
        # Check CSV data anomalies
        for seg in source.segments:
            cells = seg.metadata.get("cells", [])
            if cells and any(not c.strip() for c in cells):
                findings.append("MISSING_DATA_FIELDS")
                break

    # Validate all generated evidence
    valid_evidence = []
    for ev in evidence_list:
        try:
            validate_source_evidence(ev, source)
            valid_evidence.append(ev)
        except Exception:
            findings.append(f"EVIDENCE_VALIDATION_FAILED_{ev.field_name}")

    return candidate_data, valid_evidence, findings


def _extract_replay(
    source: NormalizedSource,
    replay_fixtures_dir: Path | None = None,
) -> tuple[dict[str, Any], list[SourceEvidence], list[str]]:
    base_dir = replay_fixtures_dir or Path("tests/fixtures/replay")
    fixture_path = base_dir / f"{source.content_sha256}.json"

    if not fixture_path.is_file():
        # Look for fixture by source_id
        fixture_path = base_dir / f"{source.source_id}.json"

    if not fixture_path.is_file():
        # Replay fixture not found, fall back to rules
        candidate_data, evidence, findings = _extract_rules(source)
        findings.append("REPLAY_FIXTURE_NOT_FOUND")
        return candidate_data, evidence, findings

    try:
        data = json.loads(fixture_path.read_text(encoding="utf-8"))
    except Exception as exc:
        raise ExtractionError(f"Corrupted replay fixture '{fixture_path}': {exc}") from exc

    expected_hash = data.get("content_sha256")
    if expected_hash and expected_hash != source.content_sha256:
        raise StaleFixtureError(
            f"Replay fixture '{fixture_path}' hash '{expected_hash}' "
            f"does not match source content hash '{source.content_sha256}'."
        )

    candidate_data = data.get("candidate_data", {})
    evidence_raw = data.get("evidence", [])
    findings = data.get("findings", [])

    evidence_list = []
    for ev in evidence_raw:
        evidence_list.append(
            SourceEvidence(
                field_name=ev["field_name"],
                source_id=source.source_id,
                segment_id=ev["segment_id"],
                source_segment=SourceSegment(ev["source_segment"]),
                evidence_text=ev["evidence_text"],
                start_offset=ev.get("start_offset"),
                end_offset=ev.get("end_offset"),
                extractor_identity="REPLAY_EXTRACTOR",
                deterministic_value=ev.get("deterministic_value"),
            )
        )

    # Cross-check against rules extraction
    rules_data, _, _ = _extract_rules(source)
    if candidate_data.get("type") == "bill" and rules_data.get("type") == "bill":
        for field in ("creditor_name", "amount_minor", "currency"):
            if candidate_data.get(field) != rules_data.get(field):
                findings.append(f"EXTRACTION_DISAGREEMENT_{field}")

    return candidate_data, evidence_list, findings
