import sys

from cosigner.cli import main


SAMPLE_EMAIL = "data/sample_bills/electricity_bill.eml"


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