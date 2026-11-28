"""
Cosigner command-line interface.
"""

import argparse
import os
import sqlite3
from pathlib import Path

from cosigner.ledger.payee_import import import_trusted_payees
from cosigner.ledger.payee_ledger import list_trusted_payees
from cosigner.pipeline.processor import process_email
from cosigner.storage.database import initialize_database, list_items
from cosigner.storage.audit import AuditError, verify_audit_chain


def get_data_directory() -> Path:
    """Return the application data directory."""

    configured_home = os.getenv("COSIGNER_HOME")

    if configured_home:
        return Path(configured_home).expanduser()

    local_app_data = os.getenv("LOCALAPPDATA")

    if local_app_data:
        return Path(local_app_data) / "cosigner"

    return Path.home() / ".cosigner"


def get_database_path() -> Path:
    return get_data_directory() / "cosigner.db"


def command_init(_args: argparse.Namespace) -> int:
    db_path = get_database_path()
    initialize_database(db_path)

    print("Cosigner database initialized.")
    print(f"Database: {db_path}")

    return 0


def command_process(args: argparse.Namespace) -> int:
    try:
        result = process_email(
            email_path=args.email,
            db_path=get_database_path(),
        )
    except (ValueError, FileNotFoundError) as exc:
        print(f"Processing failed: {exc}")
        return 1

    print("Bill processed successfully.")
    print(f"Item ID: {result.bill.item_id}")
    print(f"Creditor: {result.bill.creditor_name}")
    print(f"Amount: {result.bill.currency} {result.bill.amount_minor}")
    print(f"Due date: {result.bill.due_date}")
    print(f"Validation: {result.validation_outcome.value}")
    print(f"Policy: {result.policy_decision.value}")
    print(
        "State: "
        f"{'REVIEW_REQUIRED' if result.policy_decision.value == 'REVIEW_REQUIRED' else 'READY'}"
    )

    return 0


def command_status(_args: argparse.Namespace) -> int:
    db_path = get_database_path()

    if not db_path.exists():
        print("Cosigner has not been initialized.")
        print("Run: python -m cosigner init")
        return 0

    items = list_items(db_path)

    if not items:
        print("No bills have been processed yet.")
        return 0

    print(f"Cosigner items: {len(items)}")
    print("=" * 72)

    for item in items:
        print(f"Item ID: {item['item_id']}")
        print(f"Creditor: {item['creditor_name']}")
        print(f"Amount: {item['currency']} {item['amount_minor']}")
        print(f"Due date: {item['due_date']}")
        print(f"Validation: {item['validation_outcome']}")
        print(f"Policy: {item['policy_decision']}")
        print(f"State: {item['state']}")
        print("-" * 72)

    return 0


def command_import_payees(args: argparse.Namespace) -> int:
    """Import owner-approved trusted payees from a CSV file."""

    try:
        imported_count = import_trusted_payees(
            db_path=get_database_path(),
            csv_path=args.csv,
        )
    except (ValueError, FileNotFoundError, sqlite3.Error) as exc:
        print(f"Payee import failed: {exc}")
        return 1

    print(f"Successfully imported {imported_count} trusted payees.")
    print("Account identifiers were not displayed.")

    return 0


def command_list_payees(_args: argparse.Namespace) -> int:
    """List trusted payees without displaying sensitive payment details."""

    db_path = get_database_path()

    if not db_path.exists():
        print("Cosigner has not been initialized.")
        print("Run: python -m cosigner init")
        return 0

    try:
        payees = list_trusted_payees(db_path)
    except sqlite3.Error as exc:
        print(f"Unable to list trusted payees: {exc}")
        return 1

    if not payees:
        print("No trusted payees have been registered.")
        return 0

    print(f"Trusted payees: {len(payees)}")
    print("=" * 72)

    for payee in payees:
        status = "ACTIVE" if payee["active"] else "INACTIVE"
        print(f"Payee ID: {payee['payee_id']}")
        print(f"Creditor: {payee['creditor_name']}")
        print(f"Currency: {payee['currency']}")
        print(f"Status: {status}")
        print(f"Version: {payee['version']}")
        print("-" * 72)

    return 0


def command_audit_verify(_args: argparse.Namespace) -> int:
    """Verify the tamper-evident audit chain."""

    db_path = get_database_path()

    if not db_path.exists():
        print("Audit verification FAILED: database does not exist.")
        return 1

    try:
        result = verify_audit_chain(db_path)
    except AuditError as exc:
        print(f"Audit verification FAILED: {exc}")
        return 1

    print("Audit verification PASSED.")
    print(f"Events verified: {result['event_count']}")
    print(f"Chain head: {result['head_hash']}")
    return 0


def command_dashboard(args: argparse.Namespace) -> int:
    """Start the authenticated owner dashboard on loopback."""

    try:
        import uvicorn

        from cosigner.dashboard_app import create_app
        from cosigner.dashboard_auth import provision_dashboard_auth

        db_path = get_database_path()
        owner_token = provision_dashboard_auth(db_path)

        if owner_token is not None:
            print("First-run owner token. Save it securely:")
            print(owner_token)

        print(f"Starting owner dashboard at http://127.0.0.1:{args.port}")
        app = create_app(db_path)
        uvicorn.run(app, host="127.0.0.1", port=args.port)
        return 0
    except Exception as exc:
        print(f"Dashboard startup failed: {exc}")
        return 1


def command_sandbox(args: argparse.Namespace) -> int:
    """Start the synthetic-only payment sandbox on loopback."""

    try:
        import uvicorn

        from cosigner.sandbox.payment_sandbox import create_app

        sandbox_db = get_data_directory() / "payment_sandbox.db"
        app = create_app(sandbox_db)

        print(
            "Starting SYNTHETIC-ONLY payment sandbox "
            f"at http://127.0.0.1:{args.port}"
        )
        uvicorn.run(app, host="127.0.0.1", port=args.port)
        return 0
    except Exception as exc:
        print(f"Payment sandbox startup failed: {exc}")
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="cosigner",
        description="Cosigner bill-processing agent",
    )

    subparsers = parser.add_subparsers(
        dest="command",
        required=True,
    )

    init_parser = subparsers.add_parser(
        "init",
        help="Initialize the Cosigner database",
    )
    init_parser.set_defaults(func=command_init)

    process_parser = subparsers.add_parser(
        "process",
        help="Process one .eml bill",
    )
    process_parser.add_argument(
        "email",
        type=Path,
        help="Path to the .eml file",
    )
    process_parser.set_defaults(func=command_process)

    status_parser = subparsers.add_parser(
        "status",
        help="Show processed bills",
    )
    status_parser.set_defaults(func=command_status)

    import_parser = subparsers.add_parser(
        "import-payees",
        help="Import trusted payees from a CSV file",
    )
    import_parser.add_argument(
        "csv",
        type=Path,
        help="Path to the trusted-payee CSV file",
    )
    import_parser.set_defaults(func=command_import_payees)

    list_payees_parser = subparsers.add_parser(
        "list-payees",
        help="List trusted payees without exposing account details",
    )
    list_payees_parser.set_defaults(func=command_list_payees)
    audit_parser = subparsers.add_parser(
        "audit-verify",
        help="Verify the tamper-evident audit chain",
    )
    audit_parser.set_defaults(func=command_audit_verify)

    dashboard_parser = subparsers.add_parser(
        "dashboard",
        help="Start the authenticated owner dashboard",
    )
    dashboard_parser.add_argument(
        "--port",
        type=int,
        default=8000,
        help="Dashboard loopback port (default: 8000)",
    )
    dashboard_parser.set_defaults(func=command_dashboard)

    sandbox_parser = subparsers.add_parser(
        "sandbox",
        help="Start the synthetic-only payment sandbox",
    )
    sandbox_parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Sandbox loopback port (default: 8765)",
    )
    sandbox_parser.set_defaults(func=command_sandbox)

    return parser


def main() -> int:
    parser = build_parser()
    args = parser.parse_args()
    return args.func(args)
