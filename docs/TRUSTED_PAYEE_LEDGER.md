# Trusted Payee Ledger

Status: Implemented baseline
Version: 1.0
Date: 2026-11-28

## 1. Purpose

The trusted-payee ledger is the authoritative source of payment destination
details.

Payment destinations must never be obtained from:
- Incoming emails.
- Email attachments.
- Extracted bill fields.
- LLM output.
- Untrusted instructions.
- External documents supplied with a bill.

Only explicitly registered, owner-approved ledger records may supply payment
destination details.

## 2. CSV import format

The CSV file must contain exactly these seven columns:

- payee_id
- creditor_name
- currency
- beneficiary_name
- account_identifier
- active
- version

Header names are case-sensitive.

Example using synthetic test data:

payee_id,creditor_name,currency,beneficiary_name,account_identifier,active,version
PAYEE-001,Example Utilities,INR,Example Utilities Pvt Ltd,TEST-ACCOUNT-001,true,1
PAYEE-002,Example Water,INR,Example Water Pvt Ltd,TEST-ACCOUNT-002,true,1

These account identifiers are synthetic and must never be used for real payments.

## 3. Field validation

### payee_id
- Required.
- Only letters, digits, underscores and hyphens.
- Must be unique.
- Cannot be empty.

### creditor_name
- Required.
- Cannot be empty or whitespace-only.
- Original supplied name must be preserved.
- Normalized name is used for matching.

### currency
- Required.
- Must use three uppercase letters.
- Must be a supported ISO 4217 currency code.

### beneficiary_name
- Required.
- Cannot be empty or whitespace-only.

### account_identifier
- Required.
- Cannot be empty or whitespace-only.
- Must be treated as sensitive payment destination data.
- Must never be populated from incoming bill content.

### active
- Required.
- Must be explicitly true or false.
- Other values must be rejected.

### version
- Required.
- Must be a positive integer.
- Floating-point values and zero are rejected.

## 4. Import safety

1. Validate the complete CSV before committing any records.
2. Reject missing, duplicate or unknown columns.
3. Reject duplicate payee IDs.
4. Reject duplicate normalized creditor names for the same currency.
5. Reject malformed records.
6. Import must be atomic.
7. If any record fails validation, no records from that import may be committed.
8. Existing records must not be silently overwritten.
9. Re-importing an existing payee ID must fail unless a separately designed, explicitly authorized update operation is used.

## 5. Matching rules

Matching must use:
- Unicode NFKC normalization.
- Case folding.
- Leading and trailing whitespace removal.
- Repeated whitespace normalization.

Matching must then be exact.

Fuzzy matching, approximate matching and automatic selection between multiple candidates are prohibited.

A payee must match both:
- Normalized creditor name.
- Exact currency.

Unknown, inactive or ambiguous matches must not proceed automatically.

## 6. Versioning

Each payee record has a positive integer version.

Changes to payment destination details require an explicitly authorized update and a version increment.

Approvals must bind to the selected payee ID and version.

A changed payee record must invalidate an approval bound to an older version.

## 7. Payment boundary

The bill supplies:
- Claimed creditor name.
- Amount.
- Currency.
- Due date.
- Invoice reference.

The trusted ledger supplies:
- Payee ID.
- Beneficiary name.
- Account identifier.
- Payee version.

The payment payload must be constructed from the validated bill and trusted ledger record.

The bill must never override the ledger's beneficiary or account identifier.

## 8. Audit requirements

Ledger registration and updates must produce audit events.

Audit events must identify:
- Payee ID.
- Operation type.
- Previous version, when applicable.
- New version.
- Timestamp.
- Relevant payload hash.

Sensitive account identifiers must not be copied into ordinary audit messages or application logs.

## 9. Development and testing

- Use synthetic account identifiers in tests.
- Never commit real bank account details.
- Test atomic rollback.
- Test duplicate IDs.
- Test duplicate normalized creditor names.
- Test invalid currency and version values.
- Test inactive payee rejection.
- Test exact matching and unknown creditor rejection.
- Test that bill content cannot supply payment destination details.

## 10. Security principle

The trusted-payee ledger is a security boundary, not merely a lookup table.

No payment may be prepared for execution unless the creditor and currency resolve to one valid, active, owner-approved ledger record.

Even a successful ledger match does not authorize payment. Explicit, payload-bound human approval remains mandatory.
