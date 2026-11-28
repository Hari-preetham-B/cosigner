from pathlib import Path
import pytest
from cosigner.ingestion.snapshot import acquire_source_snapshot
from cosigner.pipeline.assessment import assess_source

def test_assess_source_email(tmp_path: Path):
    eml_file = tmp_path / "bill.eml"
    eml_content = (
        b"From: billing@trusted.com\n"
        b"To: me@example.com\n"
        b"Subject: Your Bill\n"
        b"Date: Mon, 20 Jan 2026 10:00:00 +0000\n"
        b"Message-ID: <1234@trusted.com>\n\n"
        b"Please pay $45.00 by 2026-02-15 to ACME Corp. IBAN: DE89370400440532013000.\n"
    )
    eml_file.write_bytes(eml_content)
    snap = acquire_source_snapshot(eml_file)
    res = assess_source(snap, db_path=str(tmp_path / "test.db"))
    assert res.source_id == snap.source_id
    assert res.assessment_status in ("ACCEPTED", "BILL_PROCESSED", "ASSESSED")

def test_assess_source_non_email(tmp_path: Path):
    txt_file = tmp_path / "notes.txt"
    txt_file.write_text("Just a reminder: doctor appointment on Monday at 9am.", encoding="utf-8")
    snap = acquire_source_snapshot(txt_file)
    res = assess_source(snap, db_path=str(tmp_path / "test.db"))
    assert res.source_id == snap.source_id
    assert res.assessment_status in ("ACCEPTED", "ASSESSED")
