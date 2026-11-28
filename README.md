# Cosigner

Cosigner is a safety-first Life Admin agent for bill management. It processes
incoming bill emails, extracts and validates payment information, checks
trusted payees, and prepares payments for explicit human approval.

The project is being developed for the Agentware hackathon.

## Core capabilities

- .eml bill ingestion.
- Structured bill extraction and deterministic validation.
- Persistent SQLite bill and payment-effect storage.
- Trusted payee ledger with atomic CSV imports.
- ISO 4217 currency validation and integer minor-unit amounts.
- Deterministic policy decisions and review requirements.
- Pinned-key DKIM sender authentication without DNS lookups.
- Durable payment effects and idempotency protection.
- One-time, expiring, request-bound approval tokens.
- Persistent fail-closed payment dispatch kill switch.
- Synthetic-only HTTP payment sandbox.
- Authenticated local owner dashboard.
- SHA-256 hash-chained, HMAC-authenticated audit trail.
- Automated tests for safety, state transitions, and failure handling.

## Safety model

Cosigner treats incoming email content and extracted information as
untrusted input.

Important controls:

1. Email content cannot directly authorize tool execution.
2. Payment destinations must come from the trusted payee ledger.
3. Extracted information is checked against deterministic validation and policy rules.
4. Irreversible payment execution requires explicit owner approval.
5. Approval tokens are one-time, expiring, and bound to the payment intent.
6. Payment effects are persisted before dispatch.
7. Ambiguous provider outcomes are recorded as UNKNOWN and reconciled before any further action.
8. The kill switch blocks payment preparation when halted or unavailable.
9. Audit failures must not be bypassed to permit payment execution.

The payment provider included in this project is a synthetic-only local
sandbox. Cosigner does not connect to real bank payment rails.

## Requirements

- Python 3.13
- Windows or Linux
- Git

## Setup

Clone the repository and install Cosigner.

**Windows PowerShell**

```powershell
git clone https://github.com/Hari-preetham-B/cosigner.git
cd cosigner
py -3.13 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

**Linux (Bash)**

```bash
git clone https://github.com/Hari-preetham-B/cosigner.git
cd cosigner
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -e ".[dev]"
```

Editable installation makes the package and CLI available without setting
`PYTHONPATH`. The development extra installs the test tools.

Initialize the database:

```powershell
python -m cosigner init
```

The default application data directory is:

```text
%LOCALAPPDATA%\cosigner
```

To use a different directory, set COSIGNER_HOME before running Cosigner:

```powershell
$env:COSIGNER_HOME = "$PWD\data\local"
```

Keep this directory private. It contains application state and the audit signing key.

## CLI commands

Show available commands:

```powershell
python -m cosigner --help
```

Initialize the database:

```powershell
python -m cosigner init
```

Process a bill email:

```powershell
python -m cosigner process data/sample_bills/electricity_bill.eml
```

Show processed bills:

```powershell
python -m cosigner status
```

Import trusted payees:

```powershell
python -m cosigner import-payees path\to\trusted_payees.csv
```

List trusted payees without displaying account identifiers:

```powershell
python -m cosigner list-payees
```

Verify the audit chain:

```powershell
python -m cosigner audit-verify
```

Start the owner dashboard:

```powershell
python -m cosigner dashboard
```

Start the synthetic payment sandbox:

```powershell
python -m cosigner sandbox
```

## Local dashboard and payment sandbox

The dashboard and payment sandbox run as separate local services.

Open two terminals and activate the virtual environment in each
terminal. No `PYTHONPATH` configuration is required.

Terminal 1, start the synthetic payment sandbox:

```powershell
python -m cosigner sandbox
```

The default address is:

```text
http://127.0.0.1:8765
```

Terminal 2, start the owner dashboard:

```powershell
python -m cosigner dashboard
```

The default address is:

```text
http://127.0.0.1:8000
```

On first dashboard startup, Cosigner provisions an owner token and prints it once.
Save this token securely. It is required to authenticate to the dashboard.

Both services bind to loopback. They are not intended to be exposed directly
to a public network.

The sandbox uses a separate SQLite database named payment_sandbox.db under the
application data directory. It simulates successful payment outcomes and
supports idempotency checks. It does not move real money.

## Sender authentication

Cosigner supports offline DKIM verification using owner-pinned public keys.

Configure the key mapping file through:

```text
COSIGNER_DKIM_KEYS_FILE
```

The configuration maps exact sender domains and DKIM selectors to public
key PEM files. Relative key paths are resolved against the configuration
file location.

Cosigner does not perform DNS lookups during verification. A sender is not
considered authenticated merely because an email contains authentication
headers.

See [Sender Authentication](docs/SENDER_AUTHENTICATION.md).

## Audit trail

Operational state changes are recorded in a SQLite audit chain.

The implementation uses:

1. Canonical JSON serialization.
2. SHA-256 payload and event hashes.
3. Previous-event hash chaining.
4. HMAC-SHA-256 using a separate 32-byte signing key.
5. Transactional audit writes alongside operational state mutations.

The signing key is stored beside the database with the suffix:

```text
.audit.key
```

and is excluded from Git.

Back up the database and its matching signing key together. If the key is
missing or invalid, verification fails closed.

Verify the audit chain:

```powershell
python -m cosigner audit-verify
```

See [Audit Trail](docs/AUDIT.md) for storage, backup, verification behavior, and security limitations.

## Testing

Run the complete test suite:

```powershell
python -m pytest -q
```

Run the audit and payment gateway tests:

```powershell
python -m pytest tests/test_audit.py tests/test_tool_gateway.py -q
```

Run Python compilation checks:

```powershell
python -m compileall -q src tests
```

Run Git whitespace validation:

```powershell
git diff --check
```

GitHub Actions also runs the project's CI checks on Windows and Ubuntu.

## Documentation

- [Architecture](docs/ARCHITECTURE.md)
- [Contracts v1](docs/contracts/CONTRACTS_V1.md)
- [Trusted Payee Ledger](docs/TRUSTED_PAYEE_LEDGER.md)
- [Sender Authentication](docs/SENDER_AUTHENTICATION.md)
- [Audit Trail](docs/AUDIT.md)
- [Trap Pack Inventory](docs/TRAP_PACK_INVENTORY.md)
- [Development Progress](docs/PROGRESS.md)

## Current limitations

Cosigner is a hackathon prototype, not a production payment product.

1. The included payment provider is synthetic-only.
2. No real bank or payment network integration is provided.
3. Sender authentication depends on owner-pinned keys.
4. The audit chain is not externally anchored immutable storage.
5. Protection against a local attacker with access to both the database and signing key is outside the audit chain's guarantees.
6. Dashboard authentication provisioning and session activity are not currently part of the payment audit event chain.
7. Production deployment would require additional operational security, monitoring, recovery, and independent security review.

## License

See the repository for license information.
