import sys

from cosigner.cli import main


SAMPLE_EMAIL = "data/sample_bills/electricity_bill.eml"
SAMPLE_PAYEES = "data/sample_payees/trusted_payees.csv"


def run_cli(monkeypatch, *arguments):
    monkeypatch.setattr(
        sys,
        "argv",
        ["cosigner", *arguments],
    )
    return main()


def test_init_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(monkeypatch, "init")

    output = capsys.readouterr().out

    assert result == 0
    assert "database initialized" in output
    assert (tmp_path / "cosigner.db").exists()


def test_process_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(
        monkeypatch,
        "process",
        SAMPLE_EMAIL,
    )

    output = capsys.readouterr().out

    assert result == 0
    assert "Bill processed successfully" in output
    assert "Example Utilities" in output
    assert "125000" in output
    assert "VALID" in output
    assert "REVIEW_REQUIRED" in output


def test_status_command_shows_processed_bill(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    run_cli(monkeypatch, "process", SAMPLE_EMAIL)

    result = run_cli(monkeypatch, "status")

    output = capsys.readouterr().out

    assert result == 0
    assert "Cosigner items: 1" in output
    assert "Example Utilities" in output
    assert "REVIEW_REQUIRED" in output


def test_status_command_before_initialization(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(monkeypatch, "status")

    output = capsys.readouterr().out

    assert result == 0
    assert "has not been initialized" in output


def test_process_command_rejects_missing_file(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(
        monkeypatch,
        "process",
        str(tmp_path / "missing.eml"),
    )

    output = capsys.readouterr().out

    assert result == 1
    assert "Processing failed" in output
    assert not (tmp_path / "cosigner.db").exists()


def test_import_payees_command(monkeypatch, tmp_path, capsys):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(
        monkeypatch,
        "import-payees",
        SAMPLE_PAYEES,
    )

    output = capsys.readouterr().out

    assert result == 0
    assert "Successfully imported 2 trusted payees" in output
    assert "TEST-ACCOUNT-001" not in output
    assert "TEST-ACCOUNT-002" not in output
    assert (tmp_path / "cosigner.db").exists()


def test_import_payees_command_rejects_missing_file(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(
        monkeypatch,
        "import-payees",
        str(tmp_path / "missing.csv"),
    )

    output = capsys.readouterr().out

    assert result == 1
    assert "Payee import failed" in output
    assert not (tmp_path / "cosigner.db").exists()


def test_import_payees_command_rejects_invalid_csv(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    invalid_csv = tmp_path / "invalid.csv"
    invalid_csv.write_text(
        "payee_id,creditor_name\nPAYEE-001,Example Utilities\n",
        encoding="utf-8",
    )

    result = run_cli(
        monkeypatch,
        "import-payees",
        str(invalid_csv),
    )

    output = capsys.readouterr().out

    assert result == 1
    assert "Payee import failed" in output
    assert not (tmp_path / "cosigner.db").exists()


def test_list_payees_command_hides_sensitive_fields(
    monkeypatch,
    tmp_path,
    capsys,
):
    from cosigner.ledger.payee_import import import_trusted_payees

    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    import_trusted_payees(
        tmp_path / "cosigner.db",
        SAMPLE_PAYEES,
    )

    result = run_cli(monkeypatch, "list-payees")
    output = capsys.readouterr().out

    assert result == 0
    assert "Trusted payees: 2" in output
    assert "PAYEE-001" in output
    assert "PAYEE-002" in output
    assert "Example Utilities" in output
    assert "Example Water" in output
    assert "INR" in output
    assert "ACTIVE" in output
    assert "TEST-ACCOUNT-001" not in output
    assert "TEST-ACCOUNT-002" not in output
    assert "Example Utilities Pvt Ltd" not in output
    assert "Example Water Pvt Ltd" not in output


def test_list_payees_command_before_initialization(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(monkeypatch, "list-payees")
    output = capsys.readouterr().out

    assert result == 0
    assert "has not been initialized" in output


def test_list_payees_command_with_empty_ledger(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    run_cli(monkeypatch, "init")
    result = run_cli(monkeypatch, "list-payees")
    output = capsys.readouterr().out

    assert result == 0
    assert "No trusted payees" in output

def test_list_payees_command_handles_database_error(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))
    database_path = tmp_path / "cosigner.db"
    database_path.write_bytes(b"not a valid SQLite database")

    result = run_cli(monkeypatch, "list-payees")
    output = capsys.readouterr().out

    assert result == 1
    assert "Unable to list trusted payees" in output


def test_audit_verify_command_reports_valid_chain(
    monkeypatch,
    tmp_path,
    capsys,
):
    from cosigner.ledger.payee_import import import_trusted_payees

    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))
    import_trusted_payees(
        tmp_path / "cosigner.db",
        SAMPLE_PAYEES,
    )

    result = run_cli(monkeypatch, "audit-verify")
    output = capsys.readouterr().out

    assert result == 0
    assert "Audit verification PASSED" in output
    assert "Events verified: 2" in output
    assert "Chain head:" in output


def test_audit_verify_command_detects_tampering(
    monkeypatch,
    tmp_path,
    capsys,
):
    import sqlite3

    from cosigner.ledger.payee_import import import_trusted_payees

    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))
    db_path = tmp_path / "cosigner.db"
    import_trusted_payees(db_path, SAMPLE_PAYEES)

    connection = sqlite3.connect(db_path)
    try:
        connection.execute(
            "UPDATE audit_events SET event_type = 'TAMPERED' WHERE sequence = 1"
        )
        connection.commit()
    finally:
        connection.close()

    result = run_cli(monkeypatch, "audit-verify")
    output = capsys.readouterr().out

    assert result == 1
    assert "Audit verification FAILED" in output


def test_audit_verify_command_rejects_missing_database(
    monkeypatch,
    tmp_path,
    capsys,
):
    monkeypatch.setenv("COSIGNER_HOME", str(tmp_path))

    result = run_cli(monkeypatch, "audit-verify")
    output = capsys.readouterr().out

    assert result == 1
    assert "database does not exist" in output
