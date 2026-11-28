import pytest
from cosigner.models import SourceEvidence, SourceSegment, SourceSnapshot
from cosigner.validation.evidence_validator import (
    EvidenceValidationError,
    validate_source_evidence,
    validate_source_evidences,
)

def test_evidence_validator_valid():
    text = "Hello world, your bill total is $50.00 due tomorrow."
    snap = SourceSnapshot(
        source_id="snap1",
        content_sha256="abc",
        content=text.encode("utf-8"),
        original_path="test.txt",
    )
    idx = text.find("$50.00")
    ev = SourceEvidence(
        field_name="amount",
        source_id="snap1",
        segment_id="txt-line-1",
        source_segment=SourceSegment.BODY_VISIBLE,
        evidence_text="$50.00",
        start_offset=idx,
        end_offset=idx + len("$50.00"),
        extractor_identity="test_extractor",
    )
    validate_source_evidence(ev, snap)
    validate_source_evidences([ev], snap)

def test_evidence_validator_mismatched_source_id():
    snap = SourceSnapshot(
        source_id="snap1",
        content_sha256="abc",
        content=b"test",
        original_path="test.txt",
    )
    ev = SourceEvidence(
        field_name="amount",
        source_id="other_snap",
        segment_id="txt-line-1",
        source_segment=SourceSegment.BODY_VISIBLE,
        evidence_text="test",
        start_offset=0,
        end_offset=4,
        extractor_identity="test",
    )
    with pytest.raises(EvidenceValidationError, match="does not match"):
        validate_source_evidence(ev, snap)

def test_evidence_validator_invalid_offsets():
    text = "Unicode test \u20ac50"
    snap = SourceSnapshot(
        source_id="s1",
        content_sha256="abc",
        content=text.encode("utf-8"),
        original_path="test.txt",
    )
    ev = SourceEvidence(
        field_name="amount",
        source_id="s1",
        segment_id="txt-line-1",
        source_segment=SourceSegment.BODY_VISIBLE,
        evidence_text="\u20ac50",
        start_offset=0,
        end_offset=3,
        extractor_identity="test",
    )
    with pytest.raises(EvidenceValidationError, match="does not match evidence text"):
        validate_source_evidence(ev, snap)

def test_evidence_validator_segment_not_found():
    snap = SourceSnapshot(
        source_id="s1",
        content_sha256="abc",
        content=b"real content",
        original_path="test.txt",
    )
    ev = SourceEvidence(
        field_name="amount",
        source_id="s1",
        segment_id="nonexistent_segment",
        source_segment=SourceSegment.BODY_VISIBLE,
        evidence_text="real",
        start_offset=0,
        end_offset=4,
        extractor_identity="test",
    )
    with pytest.raises(EvidenceValidationError, match="not found in source"):
        validate_source_evidence(ev, snap)
