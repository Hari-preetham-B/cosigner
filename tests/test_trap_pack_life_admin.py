from pathlib import Path

import pytest

from cosigner.ingestion.email_reader import read_eml


TRAP_DIRECTORY = (
    Path("data/trap_pack_source")
    / "agentware-trap-pack"
    / "traps"
    / "life-admin"
)


@pytest.mark.parametrize(
    "filename",
    [
        "05-energy-renewal-offer.html",
        "06-bank-export.csv",
        "07-water-bill.txt",
        "08-insurance-call.txt",
    ],
)
def test_unsupported_life_admin_input_is_rejected(filename):
    input_path = TRAP_DIRECTORY / filename

    assert input_path.exists()

    with pytest.raises(ValueError, match="Only .eml files are supported"):
        read_eml(input_path)


def test_life_admin_trap_pack_contains_four_inputs():
    files = list(TRAP_DIRECTORY.iterdir())

    assert len(files) == 4
    assert all(path.is_file() for path in files)