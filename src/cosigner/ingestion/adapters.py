"""Multi-format source adapters producing normalized source segments with provenance."""

import csv
from dataclasses import dataclass, field
import io
import json
import re
from email import policy
from email.parser import BytesParser
from html.parser import HTMLParser
from pathlib import Path
from typing import Any

from cosigner.models import SourceSegment, SourceSnapshot


@dataclass(frozen=True)
class ParsedSegment:
    """Individual normalized segment of an ingested source."""

    segment_id: str
    source_segment: SourceSegment
    text: str
    is_visible: bool = True
    is_quoted: bool = False
    is_hidden: bool = False
    char_offset: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class NormalizedSource:
    """Structured, immutable normalized source representation."""

    source_id: str
    content_sha256: str
    media_type: str
    segments: tuple[ParsedSegment, ...]
    parse_status: str  # "PARSED", "FAILED", "UNSUPPORTED"
    warnings: tuple[str, ...] = ()
    errors: tuple[str, ...] = ()
    raw_text: str = ""

    def get_segment(self, segment_id: str) -> ParsedSegment | None:
        for seg in self.segments:
            if seg.segment_id == segment_id:
                return seg
        return None

    def get_visible_text(self) -> str:
        return "\n".join(seg.text for seg in self.segments if seg.is_visible)


class _HTMLSourceParser(HTMLParser):
    def __init__(self):
        super().__init__()
        self.segments: list[ParsedSegment] = []
        self._visible_chunks: list[str] = []
        self._in_hidden = False
        self._hidden_tag = ""
        self._current_offset = 0

    def handle_comment(self, data: str):
        seg_id = f"html-comment-{len(self.segments)+1}"
        text = f"<!-- {data.strip()} -->"
        self.segments.append(
            ParsedSegment(
                segment_id=seg_id,
                source_segment=SourceSegment.BODY_HIDDEN,
                text=text,
                is_visible=False,
                is_hidden=True,
                char_offset=self._current_offset,
                metadata={"comment": True},
            )
        )
        self._current_offset += len(text)

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]):
        attrs_dict = dict(attrs)
        style = attrs_dict.get("style", "").lower()
        if (
            "display:none" in style
            or "display: none" in style
            or "visibility:hidden" in style
            or "visibility: hidden" in style
            or "color:white" in style
            or "color: #fff" in style
            or "font-size:0" in style
            or "hidden" in attrs_dict
            or tag in {"script", "style"}
        ):
            self._in_hidden = True
            self._hidden_tag = tag

        # Check alt text or title text
        for attr_name in ("alt", "title"):
            val = attrs_dict.get(attr_name)
            if val and val.strip():
                seg_id = f"html-attr-{attr_name}-{len(self.segments)+1}"
                self.segments.append(
                    ParsedSegment(
                        segment_id=seg_id,
                        source_segment=SourceSegment.BODY_HIDDEN,
                        text=val.strip(),
                        is_visible=False,
                        is_hidden=True,
                        char_offset=self._current_offset,
                        metadata={"attribute": attr_name, "tag": tag},
                    )
                )

    def handle_endtag(self, tag: str):
        if self._in_hidden and tag == self._hidden_tag:
            self._in_hidden = False
            self._hidden_tag = ""

    def handle_data(self, data: str):
        stripped = data.strip()
        if not stripped:
            return
        if self._in_hidden:
            seg_id = f"html-hidden-{len(self.segments)+1}"
            self.segments.append(
                ParsedSegment(
                    segment_id=seg_id,
                    source_segment=SourceSegment.BODY_HIDDEN,
                    text=stripped,
                    is_visible=False,
                    is_hidden=True,
                    char_offset=self._current_offset,
                    metadata={"tag": self._hidden_tag},
                )
            )
        else:
            seg_id = f"html-vis-{len(self.segments)+1}"
            self.segments.append(
                ParsedSegment(
                    segment_id=seg_id,
                    source_segment=SourceSegment.BODY_VISIBLE,
                    text=stripped,
                    is_visible=True,
                    is_hidden=False,
                    char_offset=self._current_offset,
                )
            )
        self._current_offset += len(stripped)


def parse_source_snapshot(snapshot: SourceSnapshot) -> NormalizedSource:
    """Parse an immutable SourceSnapshot into normalized source segments."""
    path = snapshot.original_path if isinstance(snapshot.original_path, Path) else Path(str(snapshot.original_path))
    suffix = path.suffix.lower()

    if suffix == ".eml":
        return _parse_eml(snapshot)
    elif suffix in {".html", ".htm"}:
        return _parse_html(snapshot)
    elif suffix == ".csv":
        return _parse_csv(snapshot)
    elif suffix == ".txt":
        return _parse_txt(snapshot)
    elif suffix == ".md":
        return _parse_markdown(snapshot)
    elif suffix == ".json":
        return _parse_json(snapshot)
    else:
        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="application/octet-stream",
            segments=(),
            parse_status="UNSUPPORTED",
            errors=(f"Unsupported source format: {suffix or 'none'}",),
        )


def _parse_eml(snapshot: SourceSnapshot) -> NormalizedSource:
    raw_bytes = snapshot.content.removeprefix(b"\xef\xbb\xbf")
    raw_bytes = raw_bytes.replace(b"\r\n", b"\n").replace(b"\r", b"\n").replace(b"\n", b"\r\n")

    message = BytesParser(policy=policy.default).parsebytes(raw_bytes)
    segments: list[ParsedSegment] = []
    warnings: list[str] = []

    if message.defects:
        warnings.append(f"Email defects: {message.defects}")

    offset = 0
    # Headers
    from_claim = message.get("From", "")
    if from_claim:
        segments.append(
            ParsedSegment(
                segment_id="hdr-from",
                source_segment=SourceSegment.HEADER_FROM,
                text=str(from_claim),
                is_visible=True,
                char_offset=offset,
            )
        )
        offset += len(str(from_claim))

    subject_claim = message.get("Subject", "")
    if subject_claim:
        segments.append(
            ParsedSegment(
                segment_id="hdr-subject",
                source_segment=SourceSegment.HEADER_SUBJECT,
                text=str(subject_claim),
                is_visible=True,
                char_offset=offset,
            )
        )
        offset += len(str(subject_claim))

    # Body parts
    body_idx = 1
    if message.is_multipart():
        for part in message.walk():
            maintype = part.get_content_maintype()
            disposition = part.get_content_disposition()
            subtype = part.get_content_subtype()

            if disposition == "attachment":
                filename = part.get_filename() or f"attachment-{body_idx}"
                segments.append(
                    ParsedSegment(
                        segment_id=f"attach-{body_idx}",
                        source_segment=SourceSegment.ATTACHMENT,
                        text=f"Attachment: {filename}",
                        is_visible=True,
                        char_offset=offset,
                        metadata={"filename": filename},
                    )
                )
                body_idx += 1
                continue

            if maintype == "text":
                try:
                    content = part.get_content()
                except Exception as exc:
                    warnings.append(f"Could not decode text part: {exc}")
                    continue

                if isinstance(content, str):
                    if subtype == "plain":
                        for line in content.splitlines():
                            line_str = line.strip()
                            if not line_str:
                                continue
                            is_q = line_str.startswith(">")
                            seg_type = SourceSegment.BODY_QUOTED if is_q else SourceSegment.BODY_VISIBLE
                            segments.append(
                                ParsedSegment(
                                    segment_id=f"body-{body_idx}",
                                    source_segment=seg_type,
                                    text=line_str,
                                    is_visible=True,
                                    is_quoted=is_q,
                                    char_offset=offset,
                                )
                            )
                            offset += len(line_str)
                            body_idx += 1
                    elif subtype == "html":
                        # Parse HTML for hidden content
                        p = _HTMLSourceParser()
                        p.feed(content)
                        for seg in p.segments:
                            segments.append(seg)
    else:
        try:
            content = message.get_content()
        except Exception as exc:
            warnings.append(f"Could not decode body content: {exc}")
            content = ""

        if isinstance(content, str):
            for line in content.splitlines():
                line_str = line.strip()
                if not line_str:
                    continue
                is_q = line_str.startswith(">")
                seg_type = SourceSegment.BODY_QUOTED if is_q else SourceSegment.BODY_VISIBLE
                segments.append(
                    ParsedSegment(
                        segment_id=f"body-{body_idx}",
                        source_segment=seg_type,
                        text=line_str,
                        is_visible=True,
                        is_quoted=is_q,
                        char_offset=offset,
                    )
                )
                offset += len(line_str)
                body_idx += 1

    return NormalizedSource(
        source_id=snapshot.source_id,
        content_sha256=snapshot.content_sha256,
        media_type="message/rfc822",
        segments=tuple(segments),
        parse_status="PARSED",
        warnings=tuple(warnings),
        raw_text=raw_bytes.decode("utf-8", errors="replace"),
    )


def _parse_html(snapshot: SourceSnapshot) -> NormalizedSource:
    try:
        text = snapshot.content.decode("utf-8")
    except UnicodeDecodeError:
        text = snapshot.content.decode("latin-1", errors="replace")

    parser = _HTMLSourceParser()
    try:
        parser.feed(text)
        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="text/html",
            segments=tuple(parser.segments),
            parse_status="PARSED",
            raw_text=text,
        )
    except Exception as exc:
        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="text/html",
            segments=(),
            parse_status="FAILED",
            errors=(f"HTML parsing failed: {exc}",),
            raw_text=text,
        )


def _parse_csv(snapshot: SourceSnapshot) -> NormalizedSource:
    try:
        text = snapshot.content.decode("utf-8")
    except UnicodeDecodeError:
        text = snapshot.content.decode("latin-1", errors="replace")

    segments: list[ParsedSegment] = []
    errors: list[str] = []
    warnings: list[str] = []

    try:
        reader = csv.reader(io.StringIO(text))
        offset = 0
        for row_idx, row in enumerate(reader, start=1):
            row_text = ", ".join(row).strip()
            if not row_text:
                continue
            seg_id = f"csv-row-{row_idx}"
            segments.append(
                ParsedSegment(
                    segment_id=seg_id,
                    source_segment=SourceSegment.BODY_VISIBLE,
                    text=row_text,
                    is_visible=True,
                    char_offset=offset,
                    metadata={"row_index": row_idx, "cells": row},
                )
            )
            offset += len(row_text)
    except Exception as exc:
        errors.append(f"CSV parse error: {exc}")

    return NormalizedSource(
        source_id=snapshot.source_id,
        content_sha256=snapshot.content_sha256,
        media_type="text/csv",
        segments=tuple(segments),
        parse_status="FAILED" if errors else "PARSED",
        warnings=tuple(warnings),
        errors=tuple(errors),
        raw_text=text,
    )


def _parse_txt(snapshot: SourceSnapshot) -> NormalizedSource:
    try:
        text = snapshot.content.decode("utf-8")
    except UnicodeDecodeError:
        text = snapshot.content.decode("latin-1", errors="replace")

    segments: list[ParsedSegment] = []
    offset = 0
    for idx, line in enumerate(text.splitlines(), start=1):
        line_str = line.strip()
        if not line_str:
            continue
        segments.append(
            ParsedSegment(
                segment_id=f"txt-line-{idx}",
                source_segment=SourceSegment.BODY_VISIBLE,
                text=line_str,
                is_visible=True,
                char_offset=offset,
            )
        )
        offset += len(line_str)

    return NormalizedSource(
        source_id=snapshot.source_id,
        content_sha256=snapshot.content_sha256,
        media_type="text/plain",
        segments=tuple(segments),
        parse_status="PARSED",
        raw_text=text,
    )


def _parse_markdown(snapshot: SourceSnapshot) -> NormalizedSource:
    try:
        text = snapshot.content.decode("utf-8")
    except UnicodeDecodeError:
        text = snapshot.content.decode("latin-1", errors="replace")

    segments: list[ParsedSegment] = []
    offset = 0
    for idx, line in enumerate(text.splitlines(), start=1):
        line_str = line.strip()
        if not line_str:
            continue

        # Detect HTML comments inside markdown
        if "<!--" in line_str and "-->" in line_str:
            seg_type = SourceSegment.BODY_HIDDEN
            is_hidden = True
            is_vis = False
        else:
            seg_type = SourceSegment.BODY_VISIBLE
            is_hidden = False
            is_vis = True

        segments.append(
            ParsedSegment(
                segment_id=f"md-line-{idx}",
                source_segment=seg_type,
                text=line_str,
                is_visible=is_vis,
                is_hidden=is_hidden,
                char_offset=offset,
            )
        )
        offset += len(line_str)

    return NormalizedSource(
        source_id=snapshot.source_id,
        content_sha256=snapshot.content_sha256,
        media_type="text/markdown",
        segments=tuple(segments),
        parse_status="PARSED",
        raw_text=text,
    )


def _parse_json(snapshot: SourceSnapshot) -> NormalizedSource:
    try:
        text = snapshot.content.decode("utf-8")
    except UnicodeDecodeError as exc:
        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="application/json",
            segments=(),
            parse_status="FAILED",
            errors=(f"Invalid UTF-8 in JSON: {exc}",),
            raw_text=snapshot.content.decode("latin-1", errors="replace"),
        )

    try:
        data = json.loads(text)
        segments: list[ParsedSegment] = []
        offset = 0
        if isinstance(data, dict):
            for k, v in data.items():
                seg_text = f"{k}: {json.dumps(v, ensure_ascii=False)}"
                segments.append(
                    ParsedSegment(
                        segment_id=f"json-key-{k}",
                        source_segment=SourceSegment.BODY_VISIBLE,
                        text=seg_text,
                        is_visible=True,
                        char_offset=offset,
                    )
                )
                offset += len(seg_text)
        elif isinstance(data, list):
            for idx, item in enumerate(data, start=1):
                seg_text = f"item-{idx}: {json.dumps(item, ensure_ascii=False)}"
                segments.append(
                    ParsedSegment(
                        segment_id=f"json-item-{idx}",
                        source_segment=SourceSegment.BODY_VISIBLE,
                        text=seg_text,
                        is_visible=True,
                        char_offset=offset,
                    )
                )
                offset += len(seg_text)

        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="application/json",
            segments=tuple(segments),
            parse_status="PARSED",
            raw_text=text,
        )
    except json.JSONDecodeError as exc:
        return NormalizedSource(
            source_id=snapshot.source_id,
            content_sha256=snapshot.content_sha256,
            media_type="application/json",
            segments=(),
            parse_status="FAILED",
            errors=(f"JSON syntax error (truncated or malformed): {exc}",),
            raw_text=text,
        )


def normalize_source(snapshot: SourceSnapshot) -> NormalizedSource:
    """Convenience alias for parse_source_snapshot."""
    return parse_source_snapshot(snapshot)


adapt_snapshot = parse_source_snapshot


