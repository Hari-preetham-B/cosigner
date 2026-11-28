# Cosigner Audit Trail

## Purpose

Cosigner maintains a tamper-evident audit trail for security-sensitive
operational state changes.

The audit trail is stored in SQLite and is designed to provide:

- A sequential record of operational events.
- SHA-256 hash chaining between events.
- HMAC authentication using an external signing key.
- Atomic audit writes alongside the corresponding database mutations.
- Fail-closed verification when audit integrity cannot be established.

The audit trail is not a replacement for database backups, operating-system
access controls, or externally anchored immutable logging.

## Storage model

The audit implementation maintains two SQLite tables.

### `audit_events`

Each event contains:

- `sequence`: monotonically increasing event sequence.
- `event_id`: randomly generated event identifier.
- `occurred_at`: UTC timestamp.
- `entity_type`: type of affected entity.
- `entity_id`: identifier of the affected entity.
- `event_type`: operational event name.
- `previous_state`: state before the operation, when applicable.
- `new_state`: state after the operation, when applicable.
- `payload_hash`: SHA-256 digest of canonical event payload data.
- `previous_event_hash`: hash of the preceding event.
- `event_hash`: SHA-256 digest of the canonical event metadata.
- `event_hmac`: HMAC-SHA-256 authentication value.

Raw payload contents are not stored in the audit event. Only their
canonicalized SHA-256 digest is retained.

Canonical JSON uses sorted keys, compact separators, and UTF-8 encoding.
This ensures deterministic hashing for equivalent event data.

### `audit_state`

This singleton table stores:

- `last_sequence`: sequence number of the most recently appended event.
- `head_hash`: hash of the most recently appended event.

The initial chain head is a 64-character zero-valued hexadecimal genesis
hash.

The persisted head allows verification to detect missing tail events as
well as changes to existing events.

## Cryptographic construction

For each event:

1. The event payload is serialized as canonical JSON.
2. SHA-256 is calculated over the canonical payload.
3. Event metadata, including the payload digest and previous event hash,
   is serialized as canonical JSON.
4. SHA-256 is calculated over that event metadata.
5. HMAC-SHA-256 is calculated over the hexadecimal event hash using the
   external signing key.
6. The event and updated chain head are written to SQLite.

The event hash links the current event to the preceding event.
The HMAC authenticates the event hash using a key stored outside the
database.

These mechanisms make unauthorized database-only modifications detectable
when the signing key remains protected.

## Signing key

The signing key is stored beside the database.

For a database named `cosigner.db`, the key filename is:

`cosigner.db.audit.key`

The key is generated using a cryptographically secure random generator
and contains 32 random bytes.

Creation uses exclusive file creation to avoid silently replacing an
existing key. The implementation flushes the key file and calls `fsync`.

On systems supporting the relevant permissions, the implementation
attempts to set restrictive file permissions (`0600`). This is best-effort
and does not replace operating-system access control configuration.

The key is excluded from Git through the `.gitignore` rule:

`*.audit.key`

Never commit the signing key, publish it, or include it in application
logs.

### Missing or invalid key

If audit events already exist and the signing key is missing, audit
operations fail closed.

A key shorter than 32 bytes is rejected.

Do not generate a replacement key to make an existing audit database
appear valid. A replacement key cannot authenticate the existing events.

## Transactional guarantees

Audit events are appended using the same SQLite connection and transaction
as the associated operational mutation.

Consequently:

- If the operational mutation commits, its audit event commits with it.
- If the audit append fails, the surrounding transaction can roll back.
- If the surrounding transaction rolls back, the audit event and associated
  state mutation are both rolled back.

This behavior prevents a successfully committed payment-state transition
from silently omitting its corresponding audit event.

The audit implementation does not independently commit the caller's
transaction.

## Audited operational events

The current integration records events for these operations:

| Event | Meaning |
|---|---|
| `ITEM_CREATED` | A bill item was persisted |
| `PAYEE_ADDED` | A trusted payee was added |
| `PAYEE_IMPORTED` | A trusted payee was imported |
| `EFFECT_CREATED` | A durable payment effect was created |
| `EFFECT_STATE_CHANGED` | A payment effect changed state |
| `APPROVAL_ISSUED` | A one-time approval was issued |
| `APPROVAL_CONSUMED` | An approval was consumed |
| `KILL_SWITCH_HALTED` | The payment dispatch kill switch was halted |
| `KILL_SWITCH_RESET` | The kill switch was explicitly reset |

Only actual kill-switch transitions generate transition events.
Repeated requests that do not change its state do not create false
transition records.

The initial RUNNING kill-switch row is database bootstrap state, not an
operational transition event.

Sensitive beneficiary and account identifiers are not included in the
payee audit payloads.

## Verification

Run verification from the project root with the virtual environment active:

`python -m cosigner audit-verify`

The command verifies:

- Audit tables exist.
- The signing key is available and valid.
- Event sequence numbers are continuous.
- Each event references the preceding event hash.
- Each event hash matches its canonical metadata.
- Each HMAC matches the signing key.
- The persisted chain head matches the final event.
- The persisted sequence count matches the number of events.

A successful verification reports the event count and chain head.

An integrity or availability failure is reported as an audit verification
failure. Do not treat an unverifiable audit database as trustworthy.

Verification does not repair, rewrite, or regenerate the audit chain.

## Backup and recovery

Back up the SQLite database and its matching audit signing key together.

For example:

- `cosigner.db`
- `cosigner.db.audit.key`

A database backup without its matching signing key cannot be independently
verified.

A signing key without its matching database does not restore the audit
history.

Protect backups containing the signing key as sensitive security material.
Restrict access to the key and backup location.

After restoring a database and key pair, run:

`python -m cosigner audit-verify`

Do not resume payment dispatch if verification fails. Investigate the
database, key, backup consistency, and filesystem permissions first.

## Security limitations

The audit chain provides tamper evidence, not absolute immutability.

In particular:

- An attacker who can modify the database but cannot access the signing
  key should not be able to produce a valid replacement chain.
- An attacker who can access both the database and signing key can
  potentially rewrite events and recompute valid hashes and HMACs.
- The chain is not anchored to a remote service or independent trusted
  timestamp authority.
- The audit trail does not protect against a compromised host, malicious
  process running with equivalent privileges, or stolen signing key.
- Hashes do not encrypt data. Event metadata remains readable in SQLite.
- The payment sandbox maintains separate synthetic provider state and is
  not part of the operational audit chain.
- Dashboard authentication provisioning and session activity are not
  currently represented as payment audit events.

For stronger production assurance, use operating-system access controls,
encrypted and access-restricted backups, independent log replication,
and external integrity anchoring.

## Operational rule

If audit storage is missing, corrupted, inaccessible, or unverifiable,
treat the audit subsystem as unavailable.

Do not bypass audit failures to permit payment execution.
