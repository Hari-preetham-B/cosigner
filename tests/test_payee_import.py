import csv
import sqlite3

import pytest

from cosigner.ledger.payee_import import (
    EXPECTED_COLUMNS,
    import_trusted_payees,
    parse_payee_csv,
)
from cosigner.ledger.payee_ledger import (
    add_trusted_payee,
    get_trusted_payee,
)
from cosigner.models_payee import TrustedPayee
from cosigner.storage.database import get_connection, initialize_database


def make_row(
    payee_id="PAYEE-001",
    creditor_name="Example Utilities",
    currency="INR",
    active="true",
    version="1",
):
    return {
        "payee_id": payee_id,
        "creditor_name": creditor_name,
        "currency": currency,
        "beneficiary_name": "Example Utilities Pvt Ltd",
        "account_identifier": "TEST-ACCOUNT-001",
        "active": active,
        "version": version,
    }


def write_csv(tmp_path, rows, headers=EXPECTED_COLUMNS):
    path = tmp_path / "payees.csv"

    with path.open("w", encoding="utf-8", newline="") as file:
        writer = csv.DictWriter(
            file,
            fieldnames=headers,
            extrasaction="ignore",
        )
        writer.writeheader()
        writer.writerows(rows)

    return path


def make_existing_payee():
    return TrustedPayee(
        payee_id="PAYEE-EXISTING",
        creditor_name="Existing Utilities",
        currency="INR",
        beneficiary_name="Existing Utilities Pvt Ltd",
        account_identifier="TEST-EXISTING-001",
        active=True,
        version=1,
    )


def count_payees(db_path):
    with get_connection(db_path) as connection:
        row = connection.execute(
            "SELECT COUNT(*) AS total FROM trusted_payees"
        ).fetchone()
    return row["total"]


def test_parse_valid_csv(tmp_path):
    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="Example Water",
            ),
        ],
    )

    payees = parse_payee_csv(path)

    assert len(payees) == 2
    assert payees[0].payee_id == "PAYEE-001"
    assert payees[1].creditor_name == "Example Water"


def test_import_valid_csv(tmp_path):
    db_path = tmp_path / "cosigner.db"
    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="Example Water",
            ),
        ],
    )

    imported = import_trusted_payees(db_path, path)

    assert imported == 2
    assert count_payees(db_path) == 2
    assert get_trusted_payee(db_path, "PAYEE-001") is not None
    assert get_trusted_payee(db_path, "PAYEE-002") is not None


def test_import_preserves_inactive_status(tmp_path):
    db_path = tmp_path / "cosigner.db"
    path = write_csv(
        tmp_path,
        [make_row(active="false")],
    )

    assert import_trusted_payees(db_path, path) == 1

    payee = get_trusted_payee(db_path, "PAYEE-001")
    assert payee is not None
    assert payee.active is False


def test_missing_csv_file_is_rejected(tmp_path):
    with pytest.raises(FileNotFoundError):
        parse_payee_csv(tmp_path / "missing.csv")


def test_empty_csv_is_rejected(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("", encoding="utf-8")

    with pytest.raises(ValueError, match="empty|header"):
        parse_payee_csv(path)


@pytest.mark.parametrize(
    "headers",
    [
        EXPECTED_COLUMNS[:-1],
        EXPECTED_COLUMNS + ("unexpected",),
        ("Payee_ID",) + EXPECTED_COLUMNS[1:],
        (
            "payee_id",
            "creditor_name",
            "currency",
            "beneficiary_name",
            "account_identifier",
            "active",
            "active",
        ),
    ],
)
def test_invalid_csv_headers_are_rejected(tmp_path, headers):
    path = write_csv(tmp_path, [make_row()], headers=headers)

    with pytest.raises(ValueError):
        parse_payee_csv(path)


@pytest.mark.parametrize(
    "field,value",
    [
        ("active", "yes"),
        ("active", "TRUE"),
        ("active", ""),
        ("version", "0"),
        ("version", "-1"),
        ("version", "1.5"),
        ("currency", "XXX"),
        ("currency", "XTS"),
        ("currency", "XAU"),
        ("currency", "DEM"),
        ("payee_id", ""),
        ("creditor_name", "   "),
        ("beneficiary_name", ""),
        ("beneficiary_name", "   "),
        ("account_identifier", ""),
        ("account_identifier", "   "),
    ],
)
def test_invalid_csv_records_are_rejected(tmp_path, field, value):
    row = make_row()
    row[field] = value
    path = write_csv(tmp_path, [row])

    with pytest.raises(ValueError, match="Invalid|must specify"):
        parse_payee_csv(path)


def test_duplicate_payee_ids_in_csv_are_rejected(tmp_path):
    path = write_csv(
        tmp_path,
        [
            make_row(payee_id="PAYEE-DUPLICATE"),
            make_row(
                payee_id="PAYEE-DUPLICATE",
                creditor_name="Another Utilities",
            ),
        ],
    )

    with pytest.raises(ValueError, match="duplicate payee ID"):
        parse_payee_csv(path)


def test_duplicate_normalized_creditors_in_csv_are_rejected(tmp_path):
    path = write_csv(
        tmp_path,
        [
            make_row(creditor_name="Example Utilities"),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="  EXAMPLE   UTILITIES  ",
            ),
        ],
    )

    with pytest.raises(ValueError, match="duplicate normalized creditor"):
        parse_payee_csv(path)


def test_extra_csv_columns_in_record_are_rejected(tmp_path):
    path = tmp_path / "extra.csv"
    path.write_text(
        ",".join(EXPECTED_COLUMNS)
        + "\n"
        + "PAYEE-001,Example Utilities,INR,Example Utilities Pvt Ltd,"
        + "TEST-001,true,1,EXTRA\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="extra columns"):
        parse_payee_csv(path)


def test_missing_csv_columns_in_record_are_rejected(tmp_path):
    path = tmp_path / "missing-column.csv"
    path.write_text(
        ",".join(EXPECTED_COLUMNS)
        + "\n"
        + "PAYEE-001,Example Utilities,INR,Example Utilities Pvt Ltd,"
        + "TEST-001,true\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="missing columns"):
        parse_payee_csv(path)


def test_malformed_csv_syntax_is_rejected(tmp_path):
    path = tmp_path / "malformed.csv"
    path.write_text(
        ",".join(EXPECTED_COLUMNS)
        + '\nPAYEE-001,"Example Utilities,INR,Example Utilities Pvt Ltd,'
        + "TEST-001,true,1\n",
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="malformed CSV"):
        parse_payee_csv(path)


def test_empty_records_are_rejected(tmp_path):
    path = write_csv(tmp_path, [])

    with pytest.raises(ValueError, match="no trusted-payee"):
        parse_payee_csv(path)


def test_invalid_later_record_does_not_import_earlier_record(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    valid = make_row()
    invalid = make_row(
        payee_id="PAYEE-002",
        creditor_name="Example Water",
        currency="XXX",
    )

    path = write_csv(tmp_path, [valid, invalid])

    with pytest.raises(ValueError):
        import_trusted_payees(db_path, path)

    assert count_payees(db_path) == 0


def test_mid_batch_database_failure_rolls_back_all_insertions(tmp_path):
    db_path = tmp_path / "cosigner.db"
    initialize_database(db_path)

    with get_connection(db_path) as connection:
        connection.execute(
            """
            CREATE TRIGGER reject_second_payee
            BEFORE INSERT ON trusted_payees
            WHEN NEW.payee_id = 'PAYEE-002'
            BEGIN
                SELECT RAISE(ABORT, 'forced insert failure');
            END;
            """
        )

    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="Example Water",
            ),
        ],
    )

    with pytest.raises(sqlite3.IntegrityError, match="forced insert failure"):
        import_trusted_payees(db_path, path)

    assert count_payees(db_path) == 0


def test_existing_payee_id_conflict_rolls_back_entire_import(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_existing_payee())

    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-EXISTING",
                creditor_name="Different Creditor",
            ),
        ],
    )

    with pytest.raises(ValueError, match="existing payee ID"):
        import_trusted_payees(db_path, path)

    assert count_payees(db_path) == 1
    assert get_trusted_payee(db_path, "PAYEE-001") is None


def test_existing_normalized_creditor_conflict_rolls_back_import(tmp_path):
    db_path = tmp_path / "cosigner.db"
    add_trusted_payee(db_path, make_existing_payee())

    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="  EXISTING   UTILITIES ",
            ),
        ],
    )

    with pytest.raises(ValueError, match="existing normalized"):
        import_trusted_payees(db_path, path)

    assert count_payees(db_path) == 1
    assert get_trusted_payee(db_path, "PAYEE-001") is None


def test_import_never_overwrites_existing_payee(tmp_path):
    db_path = tmp_path / "cosigner.db"
    existing = make_existing_payee()
    add_trusted_payee(db_path, existing)

    path = write_csv(
        tmp_path,
        [
            make_row(
                payee_id="PAYEE-EXISTING",
                creditor_name="Replacement Utilities",
            )
        ],
    )

    with pytest.raises(ValueError, match="existing payee ID"):
        import_trusted_payees(db_path, path)

    retrieved = get_trusted_payee(db_path, "PAYEE-EXISTING")

    assert retrieved == existing
    assert count_payees(db_path) == 1



def test_reordered_csv_headers_are_rejected(tmp_path):
    reordered_headers = (
        "creditor_name",
        "payee_id",
        "currency",
        "beneficiary_name",
        "account_identifier",
        "active",
        "version",
    )

    path = write_csv(
        tmp_path,
        [make_row()],
        headers=reordered_headers,
    )

    with pytest.raises(ValueError, match="exactly the seven"):
        parse_payee_csv(path)

def test_invalid_utf8_csv_is_rejected(tmp_path):
    path = tmp_path / "invalid-encoding.csv"
    header = ",".join(EXPECTED_COLUMNS).encode("utf-8")
    invalid_bytes = bytes([10, 255, 254])
    path.write_bytes(header + invalid_bytes)

    with pytest.raises(ValueError, match="valid UTF-8"):
        parse_payee_csv(path)



def test_csv_import_appends_one_audit_event_per_payee(tmp_path):
    from cosigner.storage.audit import verify_audit_chain

    db_path = tmp_path / "audited-import.db"
    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="Example Water",
                active="false",
            ),
        ],
    )

    assert import_trusted_payees(db_path, path) == 2

    result = verify_audit_chain(db_path)
    assert result["valid"] is True
    assert result["event_count"] == 2

    with get_connection(db_path) as connection:
        events = connection.execute(
            """
            SELECT entity_type, entity_id, event_type, new_state
            FROM audit_events
            ORDER BY sequence
            """
        ).fetchall()

    assert [
        (row["entity_type"], row["entity_id"], row["event_type"], row["new_state"])
        for row in events
    ] == [
        ("payee", "PAYEE-001", "PAYEE_IMPORTED", "ACTIVE"),
        ("payee", "PAYEE-002", "PAYEE_IMPORTED", "INACTIVE"),
    ]


def test_csv_import_rolls_back_all_payees_when_audit_append_fails(
    tmp_path,
    monkeypatch,
):
    import cosigner.ledger.payee_import as import_module

    db_path = tmp_path / "import-audit-failure.db"
    path = write_csv(
        tmp_path,
        [
            make_row(),
            make_row(
                payee_id="PAYEE-002",
                creditor_name="Example Water",
            ),
        ],
    )

    def reject_audit(*args, **kwargs):
        raise RuntimeError("forced audit failure")

    monkeypatch.setattr(import_module, "append_event", reject_audit)

    with pytest.raises(RuntimeError, match="forced audit failure"):
        import_trusted_payees(db_path, path)

    assert count_payees(db_path) == 0

    with get_connection(db_path) as connection:
        audit_table = connection.execute(
            """
            SELECT name
            FROM sqlite_master
            WHERE type = 'table' AND name = 'audit_events'
            """
        ).fetchone()

        if audit_table is None:
            event_count = 0
        else:
            event_count = connection.execute(
                "SELECT COUNT(*) FROM audit_events"
            ).fetchone()[0]

    assert event_count == 0
