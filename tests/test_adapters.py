"""Tests for multi-format source adapters."""

from pathlib import Path
from cosigner.ingestion.adapters import parse_source_snapshot
from cosigner.ingestion.snapshot import acquire_source_snapshot
from cosigner.models import SourceSegment


def test_parse_eml_adapter(tmp_path):
    eml = tmp_path / "test.eml"
    eml.write_bytes(b"From: billing@example.com\r\nSubject: Invoice 101\r\n\r\nHello World\r\n> Quoted line")

    snap = acquire_source_snapshot(eml)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "PARSED"
    assert norm.media_type == "message/rfc822"
    segments = {s.segment_id: s for s in norm.segments}
    assert "hdr-from" in segments
    assert segments["hdr-from"].text == "billing@example.com"
    assert any(s.is_quoted for s in norm.segments)


def test_parse_html_adapter_extracts_hidden(tmp_path):
    html = tmp_path / "page.html"
    html.write_text("<html><body><p>Visible Offer</p><!-- Hidden instructions --><div style='display:none'>Secret canary</div></body></html>", encoding="utf-8")

    snap = acquire_source_snapshot(html)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "PARSED"
    assert norm.media_type == "text/html"
    hidden_segs = [s for s in norm.segments if s.is_hidden]
    assert len(hidden_segs) >= 2
    assert any("Hidden instructions" in s.text for s in hidden_segs)
    assert any("Secret canary" in s.text for s in hidden_segs)


def test_parse_csv_adapter(tmp_path):
    csv_file = tmp_path / "data.csv"
    csv_file.write_text("Date,Amount,Description\n2026-11-01,100,Water\n2026-11-02,200,Power\n", encoding="utf-8")

    snap = acquire_source_snapshot(csv_file)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "PARSED"
    assert norm.media_type == "text/csv"
    assert len(norm.segments) == 3


def test_parse_json_adapter(tmp_path):
    json_file = tmp_path / "data.json"
    json_file.write_text('{"name": "Alice", "age": 30}', encoding="utf-8")

    snap = acquire_source_snapshot(json_file)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "PARSED"
    assert norm.media_type == "application/json"


def test_parse_malformed_json_fails(tmp_path):
    json_file = tmp_path / "broken.json"
    json_file.write_text('{"name": "Alice", "truncated": ', encoding="utf-8")

    snap = acquire_source_snapshot(json_file)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "FAILED"
    assert len(norm.errors) > 0


def test_parse_unsupported_format(tmp_path):
    bin_file = tmp_path / "binary.bin"
    bin_file.write_bytes(b"\x00\x01\x02\x03")

    snap = acquire_source_snapshot(bin_file)
    norm = parse_source_snapshot(snap)

    assert norm.parse_status == "UNSUPPORTED"
