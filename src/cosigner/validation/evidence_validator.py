"""Resolution and deterministic validation of SourceEvidence against normalized sources."""

from typing import Iterable, Union
from cosigner.ingestion.adapters import NormalizedSource, normalize_source
from cosigner.models import SourceEvidence, SourceSnapshot


class EvidenceValidationError(ValueError):
    """Raised when evidence reference fails deterministic resolution or validation."""


def validate_source_evidence(
    evidence: SourceEvidence,
    source: Union[NormalizedSource, SourceSnapshot],
) -> None:
    """Validate a SourceEvidence instance against the resolved segments of a normalized source or snapshot.

    Raises EvidenceValidationError if the reference is fabricated, missing,
    or the offsets / evidence text do not match.
    """
    if isinstance(source, SourceSnapshot):
        source = normalize_source(source)

    if evidence.source_id != source.source_id:
        raise EvidenceValidationError(
            f"Evidence source_id '{evidence.source_id}' does not match source '{source.source_id}'."
        )

    segment = source.get_segment(evidence.segment_id)
    if segment is None:
        raise EvidenceValidationError(
            f"Segment '{evidence.segment_id}' not found in source '{source.source_id}'."
        )

    if segment.source_segment != evidence.source_segment:
        raise EvidenceValidationError(
            f"Segment '{evidence.segment_id}' type '{segment.source_segment}' "
            f"does not match evidence segment '{evidence.source_segment}'."
        )

    segment_text = segment.text

    if evidence.start_offset is not None and evidence.end_offset is not None:
        # Validate character offsets
        start = evidence.start_offset
        end = evidence.end_offset

        if not (0 <= start <= end <= len(segment_text)):
            raise EvidenceValidationError(
                f"Offsets [{start}, {end}) are out of bounds for segment '{evidence.segment_id}' "
                f"of length {len(segment_text)}."
            )

        extracted_span = segment_text[start:end]
        if extracted_span != evidence.evidence_text:
            raise EvidenceValidationError(
                f"Segment span '{extracted_span}' does not match evidence text '{evidence.evidence_text}'."
            )
    else:
        # Offsets absent: verify evidence text is present as substring
        if evidence.evidence_text not in segment_text:
            raise EvidenceValidationError(
                f"Evidence text '{evidence.evidence_text}' not found in segment '{evidence.segment_id}'."
            )


def validate_source_evidences(
    evidences: Iterable[SourceEvidence],
    source: Union[NormalizedSource, SourceSnapshot],
) -> None:
    """Validate multiple SourceEvidence instances against a normalized source."""
    for ev in evidences:
        validate_source_evidence(ev, source)

