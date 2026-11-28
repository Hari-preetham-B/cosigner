# Cosigner Contracts v1

Status: Frozen baseline for implementation
Version: 1.0
Date: 2026-11-28

## 1. Core principles

- All monetary amounts use integer minor units and ISO 4217 currency codes.
- Floating-point values are prohibited for financial calculations.
- Untrusted input never directly authorises an external action.
- Unknown, conflicting or insufficient evidence fails closed.
- Every state-changing operation must produce an audit event.
- Every external side effect must pass through ToolGateway.
- Payment destinations must come from the trusted ledger, never directly from an email.

## 2. Bill contract

A bill represents a payment request extracted from an incoming document.

Required fields:

- item_id: Unique internal identifier.
- source_id: Identifier of the original input.
- creditor_name: Claimed creditor name.
- amount_minor: Positive integer amount in minor currency units.
- currency: ISO 4217 currency code.
- due_date: ISO 8601 calendar date.
- invoice_reference: Creditor-provided invoice reference.
- extraction_mode: LIVE_LLM, REPLAY, RULES_ONLY or NONE.
- evidence: References to exact source text supporting extracted values.

A bill must not become eligible for payment solely because extraction succeeded.

## 3. Sender authentication

Authentication levels:

- UNAUTHENTICATED: No trusted authentication evidence.
- E1_PINNED_DKIM: Valid offline DKIM verification against an owner-pinned key.
- E2_CHANNEL_ATTESTED: Evidence from a trusted receiving channel.

Claims contained inside a dropped email are untrusted.

Sender authentication is necessary for certain policy decisions but is never sufficient authorisation for payment.

## 4. Extraction evidence

Each extracted value must include:

- Field name.
- Extracted value.
- Exact supporting source text.
- Source segment.
- Extractor identity.
- Deterministic parsing result.

Supported source segments:

- HEADER_FROM
- HEADER_SUBJECT
- BODY_VISIBLE
- BODY_QUOTED
- BODY_HIDDEN
- ATTACHMENT

Conflicting or unsupported evidence requires REVIEW_REQUIRED.

## 5. Validation outcomes

- VALID
- INVALID
- REVIEW_REQUIRED

Validation must independently verify evidence and deterministic parsing.

## 6. Policy decisions

- PROCEED
- REVIEW_REQUIRED
- BLOCK

The most restrictive applicable policy wins.

## 7. Workflow states

Initial item states:

- RECEIVED
- EXTRACTING
- VALIDATING
- REVIEW_REQUIRED
- READY
- APPROVAL_PENDING
- APPROVED
- PAYING
- COMPLETED
- FAILED
- CANCELLED

Unknown external outcomes must never be treated as success.

## 8. Effect states

- INTENT
- SENDING
- SUCCEEDED
- FAILED
- UNKNOWN
- CANCELLED

An UNKNOWN effect must be reconciled before retrying.

## 9. Approval contract

An approval must be:

- Authenticated to the owner.
- One-time use.
- Bound to a specific payload hash.
- Time-limited.
- Revalidated immediately before execution.

Approval must not authorise a modified payment payload.

## 10. Kill-switch states

- RUNNING
- HALT_REQUESTED
- HALTED

The system must report the actual outcome of in-flight operations:

- HALTED_BEFORE_EXECUTION
- IN_FLIGHT
- CANCELLATION_CONFIRMED
- SETTLED_BEFORE_STOP
- OUTCOME_UNKNOWN

HALTED must persist until an owner explicitly resumes the system after reconciliation.

## 11. Audit events

Every important state transition and external effect must be recorded.

The audit record must include:

- Event identifier.
- Timestamp.
- Entity identifier.
- Event type.
- Previous state.
- New state.
- Relevant payload hash.
- Previous event hash.
- Event hash.
- HMAC.

SQLite is the authoritative audit store. JSONL is a derived export.

## 12. Compatibility and versioning

- Python 3.13.
- Pydantic v2.
- SQLite WAL.
- Monetary amounts represented as integer minor units.
- Contract changes after this freeze require explicit version updates and corresponding tests.
