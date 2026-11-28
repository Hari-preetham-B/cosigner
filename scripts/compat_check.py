from datetime import datetime
from importlib.metadata import PackageNotFoundError, version
import sys
import sqlite3
import tempfile
from zoneinfo import ZoneInfo

from pathlib import Path
import fastapi
import httpx
import hypothesis
import pydantic
import pytest

PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT / "src"))

from cosigner.models import CosignerBaseModel


def check_imports():
    print("[PASS] Core Python dependencies imported")
    print(f"       Pydantic: {pydantic.__version__}")
    print(f"       FastAPI: {fastapi.__version__}")
    print(f"       HTTPX: {httpx.__version__}")
    print(f"       Hypothesis: {hypothesis.__version__}")
    print(f"       Pytest: {pytest.__version__}")
    assert CosignerBaseModel is not None


def check_sqlite_wal():
    with tempfile.TemporaryDirectory() as temp_dir:
        database_path = Path(temp_dir) / "compat_test.db"

        connection = sqlite3.connect(database_path)
        try:
            mode = connection.execute(
                "PRAGMA journal_mode=WAL"
            ).fetchone()[0]

            assert mode.lower() == "wal", f"Unexpected SQLite mode: {mode}"
            connection.execute("CREATE TABLE compatibility_test (id INTEGER)")
            connection.commit()
        finally:
            connection.close()

    print("[PASS] SQLite WAL mode works")


def check_timezone():
    kolkata = ZoneInfo("Asia/Kolkata")
    current_time = datetime.now(kolkata)

    assert current_time.utcoffset().total_seconds() == 19800
    print("[PASS] Asia/Kolkata timezone data works")


def check_httpx():
    with httpx.Client() as client:
        assert client is not None

    print("[PASS] HTTPX client can be created and closed")


def check_radicale():
    try:
        radicale_version = version("Radicale")
        print(f"[PASS] Radicale is installed: {radicale_version}")
    except PackageNotFoundError:
        print("[INFO] Radicale is not installed yet (optional at this stage)")


def main():
    print("Cosigner compatibility check")
    print("=" * 32)

    checks = [
        check_imports,
        check_sqlite_wal,
        check_timezone,
        check_httpx,
        check_radicale,
    ]

    for check in checks:
        check()

    print("=" * 32)
    print("Compatibility check completed successfully.")


if __name__ == "__main__":
    main()
