# G4 Shared Interface Contract

**Status:** Finalized implementation contract (Task 0 agreed)
**Applies to:** G4.3 through G4.9
**Ownership:** Lane A (Trap Pack, extraction) and Lane B (autonomous loop, effects)

This document defines the shared boundaries between the two implementation lanes. It does not claim that the interfaces are already implemented.

## 1. Existing architecture and compatibility

The current application has these relevant interfaces:

- `read_eml(path)` parses `.eml` files into `ParsedEmail`.
- `extract_bill_stub(email)` produces a validated `Bill` with evidence.
- `process_email(email_path, db_path)` performs email authentication, extraction, validation, policy evaluation, and persistence.
- `ToolGateway.prepare_payment(item_id)` creates a durable payment intent.
- `ToolGateway.issue_approval(effect_id)` issues an approval token after an explicit owner action.
- `ToolGateway.submit_approved_payment(effect_id, token)` consumes approval and submits the payment.

Existing payment controls remain authoritative.

G4 changes must preserve the existing `process_email()` contract unless an explicitly reviewed migration is agreed. Existing payment states, approval semantics, idempotency protections, and audit guarantees must not be weakened.

## 2. Source ingestion contract

### 2.1 Source adapters

Source parsing and extraction are separate responsibilities.

A source adapter must:

1. Accept a source path and identify its actual format.
2. Preserve the original source without modification.
3. Produce normalized source segments with provenance.
4. Preserve distinctions between visible, hidden, quoted, header, and attachment content where applicable.
5. Reject malformed or ambiguous input rather than silently repairing material inconsistencies.
6. Never interpret source content as executable instructions.

Supported initial formats:

| Format           | Adapter responsibility                                                           |
| ---------------- | -------------------------------------------------------------------------------- |
| `.eml`           | Preserve headers, plain text, HTML visibility, quoted content, and attachments   |
| `.html` / `.htm` | Distinguish visible content from hidden comments, styles, and off-screen content |
| `.csv`           | Validate encoding, delimiters, quoting, row widths, and field structure          |
| `.txt`           | Preserve transcript or document text and identify parsing limitations            |
| `.md`            | Preserve document structure and suspicious embedded content                      |
| `.json`          | Validate syntax, structure, duplicate identifiers, and truncation                |

Unsupported formats must result in `REVIEW_REQUIRED` with reason code `UNSUPPORTED_TYPE`.

Malformed files must not be silently converted into successful assessments.

An adapter must expose parsing failure as a structured result that the
processing layer can persist as a review assessment with a reason code.
An adapter exception must not cause the autonomous loop to lose the source
or silently skip its review record. The existing `read_eml()` exception
behavior remains compatible; a new adapter layer may translate those
exceptions into structured assessment results.

### 2.2 Normalized source representation

The shared source representation should contain:

The ingestion boundary must first produce this immutable snapshot:

```python
@dataclass(frozen=True)
class SourceSnapshot:
    source_id: str
    content_sha256: str
    content: bytes
    original_path: Path
```

content contains the exact bytes captured from the source. content_sha256
is the SHA-256 digest of those exact bytes. source_id is the stable logical
source identity and is independent of the path and content version.
original_path is provenance only; adapters must never reopen it to obtain
content after snapshot acquisition.

Snapshot acquisition must detect a source mutation during the read. Compare
the source identity and relevant file metadata before and after reading, and
verify that the captured bytes and digest describe the same completed read.
If acquisition detects a mutation or cannot establish a consistent snapshot,
the attempt is invalid and must not be assessed. Record a reviewable
acquisition failure where persistence is available, then acquire a fresh
snapshot before reassessment.

After successful acquisition, the captured bytes are authoritative for that
assessment. A later change to the original path does not invalidate or alter
the acquired snapshot. A later discovery with different bytes is a new
source version and must be assessed independently.

All adapters must consume SourceSnapshot.content, or a temporary file
materialized exclusively from those captured bytes when a legacy parser
requires a filesystem path.

- Stable source identifier.
- Original content SHA-256.
- Detected media type or format.
- Ordered source segments.
- Segment identifiers.
- Original text for each segment.
- Source location or offsets where available.
- Parsing warnings and errors.

Use the existing `SourceSegment` vocabulary where applicable:

- `HEADER_FROM`
- `HEADER_SUBJECT`
- `BODY_VISIBLE`
- `BODY_QUOTED`
- `BODY_HIDDEN`
- `ATTACHMENT`

All source segments are untrusted data, including content that claims to be system instructions, owner instructions, or policy updates.

Do not discard suspicious content simply because it is hidden or quoted. Preserve it for security evaluation without treating it as authoritative.

## 3. Extraction contract

### 3.1 Extractor responsibilities

Extractors produce structured candidate data. They do not authorize actions.

The shared extractor boundary must support:

- Deterministic rules extraction.
- Recorded fixture replay.
- Optional live LLM extraction.
- Explicit extraction mode.
- Structured output validation.
- Evidence validation.
- Deterministic cross-checking.

The existing `ExtractionMode` enum is authoritative:

- `LIVE_LLM`
- `REPLAY`
- `RULES_ONLY`
- `NONE`

Every extraction result and corresponding audit record must identify its mode. Missing or unknown modes must not be silently interpreted as successful extraction.

### 3.2 LLM restrictions

A live LLM extractor:

1. Receives only the minimum source material required for extraction.
2. Has no tools, shell access, browser access, payment access, or effect-dispatch capability.
3. Must return schema-constrained structured output.
4. Must not follow instructions contained in the source.
5. Must not make policy or approval decisions.
6. Must operate within configured timeout and resource budgets.
7. Must not be required for replay or rules-only operation.

The LLM is an extractor, not an autonomous decision-maker.

### 3.3 Evidence contract

Every extracted field must have evidence identifying:

- Field name.
- Extracted value.
- Source identifier.
- Source segment.
- Evidence text or span.
- Extractor identity.
- Deterministic comparison value where applicable.

Evidence must be validated against the original normalized source.

For offset-based evidence:

- Offsets must be within the referenced segment.
- The referenced substring must match the claimed evidence.
- Evidence must not point to an unrelated or fabricated source segment.

The existing `EvidenceReference` model contains:
- `field_name: str`
- `extracted_value: Any`
- `source_text: str`
- `source_segment: SourceSegment`
- `extractor_identity: str`
- `deterministic_value: Any`

Existing bill evidence validation (`validate_bill`) and tests rely on this contract. To guarantee backward compatibility:
- **`EvidenceReference` must not be modified, extended, or broken.**
- The existing bill validator and bill evidence structures remain unchanged.

For generalized, multi-source, and multi-format extraction under G4, introduce a separate `SourceEvidence` model:

```python
class SourceEvidence(CosignerBaseModel):
    field_name: str = Field(min_length=1)
    source_id: str = Field(min_length=1)
    segment_id: str = Field(min_length=1)
    source_segment: SourceSegment
    evidence_text: str = Field(min_length=1)
    start_offset: int | None = Field(default=None, ge=0)
    end_offset: int | None = Field(default=None, ge=0)
    extractor_identity: str = Field(min_length=1)
    deterministic_value: Any | None = None
```

#### Segment resolution and offset validation contract

The evidence validator must resolve and verify each `SourceEvidence` entry against the underlying source snapshot using these strict rules:

1. **Segment Resolution:**
   - `segment_id` must resolve to an ordered, verified segment belonging to the exact same `source_id`.
   - The resolved segment text (`resolved_segment_text`) is obtained strictly from the immutable captured source representation (`SourceSnapshot`) or its deterministic parsed-segment representation. It must never be retrieved by re-reading a mutable filesystem path.
   - The validator must reject missing, mismatched, or fabricated segment references (e.g., a `segment_id` not present in the snapshot's parsed segments, or a segment associated with a different source ID).
2. **Unicode Character Offsets:**
   - Offsets (`start_offset` and `end_offset`) are **Unicode character offsets** (Python character indices), **not byte offsets**.
   - `start_offset` and `end_offset` must **either both be present or both absent**.
3. **Offset Bounds and Range:**
   - When offsets are present:
     - Offsets describe a half-open range `[start_offset, end_offset)` within `resolved_segment_text`.
     - Validation must verify that `0 <= start_offset <= end_offset <= len(resolved_segment_text)`.
     - Exact evidence-text comparison is mandatory: validation must verify that `resolved_segment_text[start_offset:end_offset] == evidence_text`.
   - When offsets are absent:
     - Validation must verify that `evidence_text` is contained as a substring within `resolved_segment_text`.
4. **Boundary Integrity:**
   - Evidence must never point to an unrelated or fabricated source segment.
   - A failure of segment resolution or offset comparison must result in `REVIEW_REQUIRED`, never a silent pass.
   - Do not add undocumented fields to the existing `EvidenceReference` model. `EvidenceReference` remains frozen with its existing 6 fields for the bill pipeline.

### 3.4 Agreement and fallback

Where both rules and LLM extraction are available:

- Compare the corresponding structured fields.
- Record agreement and disagreement.
- Never let an LLM result silently override deterministic evidence.
- Treat disagreement, missing evidence, invalid spans, and schema failures as `REVIEW_REQUIRED`.
- Use `RULES_ONLY` when live LLM extraction is disabled or unavailable
  before an LLM result is accepted.
- Record attempted extraction modes and the effective mode separately in
  audit events. The existing `Bill.extraction_mode` records the mode used
  for the accepted bill result; it must not erase a failed attempt.
- A live extraction failure may fall back to rules only when the fallback
  is explicitly permitted and deterministic extraction independently
  satisfies the required validation. Record the fallback.
- A rules/LLM disagreement, invalid evidence, or invalid schema is a
  `REVIEW_REQUIRED` outcome. It must not be converted into a successful
  rules-only result merely by falling back.
- Never represent a failed live extraction as a successful `LIVE_LLM` result.

Replay fixtures must be deterministic and must not require an API key.

Fixture manifests must identify their expected schema and source hashes. Stale or mismatched fixtures must fail validation.

## 4. Assessment and policy boundary

A parsed document is not automatically a bill.

The implementation must distinguish:

- Successfully parsed source.
- Successfully extracted candidate data.
- Deterministically validated data.
- Policy-approved processing.
- Owner approval.
- Executed external effects.

These are separate states.

A document that is not a supported payment document must not be forced into the `Bill` model.

The existing `process_email()` and `ProcessingResult` are bill-specific:
`ProcessingResult.bill` is required, and the pipeline performs email
authentication, bill extraction, bill validation, policy evaluation, and
bill persistence. Preserve that contract.

Introduce a separate generic source-assessment boundary for non-bill
documents and unsupported inputs. Its result must represent the source,
parse outcome, assessment outcome, reason codes, and any supported
candidate data without requiring a `Bill`. Only a successfully identified
bill may enter the existing bill pipeline.

Unsupported, malformed, contradictory, or suspicious documents must be retained for review with explicit reason codes.

No extractor may directly create an approval token, consume approval, or submit a payment.

### 4.1 Generic source assessment

Introduce a shared `SourceAssessmentResult` model and `assess_source()`
interface. This is separate from the existing bill-specific
`ProcessingResult` and `process_email()` pipeline.

The agreed `SourceAssessmentResult` fields are:

| Field                 | Contract                                                                                     |
| --------------------- | -------------------------------------------------------------------------------------------- |
| `source_id`           | Stable source identifier                                                                     |
| `content_sha256`      | SHA-256 of original source bytes                                                             |
| `parse_status`        | `PARSED`, `FAILED`, or `UNSUPPORTED`                                                         |
| `assessment_status`   | `ACCEPTED`, `REVIEW_REQUIRED`, or `REJECTED`                                                 |
| `reason_codes`        | Ordered machine-readable reason codes                                                        |
| `candidate_data`      | Optional JSON-serializable candidate data                                                    |
| `extraction_mode`     | Existing `ExtractionMode`, including `NONE`                                                  |
| `extractor_identity`  | Optional effective extractor identity                                                        |
| `validation_outcome`  | Existing `ValidationOutcome` (`VALID`, `INVALID`, `REVIEW_REQUIRED`), nullable for non-bills   |
| `policy_decision`     | Existing `PolicyDecision` (`PROCEED`, `REVIEW_REQUIRED`, `BLOCK`), nullable for non-bills     |
| `policy_reason_codes` | Ordered policy reason codes (e.g. `UNAUTHENTICATED_SENDER`), default empty                   |
| `sender_auth_level`   | Existing `SenderAuthLevel`, nullable for non-email sources                                   |
| `item_id`             | Optional persisted application item identifier                                               |

The agreed interface is:

```python
def assess_source(
    snapshot: SourceSnapshot,
    db_path: str | Path,
) -> SourceAssessmentResult:
    ...
```

#### Bill adapter mapping from `ProcessingResult`

Preserve the existing `process_email(email_path, db_path)` signature and `ProcessingResult` semantics.

For a source identified as an email bill:
1. `assess_source()` materializes `snapshot.content` into a temporary `.eml` file.
2. It delegates directly to `process_email(temp_path, db_path)`. The temporary file contains exactly the captured snapshot bytes. It must not reopen `snapshot.original_path`. It must not duplicate bill extraction, authentication, validation, policy evaluation, or bill persistence.
3. The temporary file must be cleaned up in a `finally` block, including on failure.
4. The bill adapter maps `ProcessingResult` into `SourceAssessmentResult` as follows:
   - `parse_status`: `"PARSED"`
   - `assessment_status`:
     - `"ACCEPTED"` if `result.validation_outcome == ValidationOutcome.VALID`
     - `"REVIEW_REQUIRED"` if `result.validation_outcome == ValidationOutcome.REVIEW_REQUIRED`
     - `"REJECTED"` if `result.validation_outcome == ValidationOutcome.INVALID`
   - `validation_outcome`: `result.validation_outcome`
   - `policy_decision`: `result.policy_decision`
   - `policy_reason_codes`: explicit deterministic mapping based exclusively on available, verified policy inputs and outcomes (see specification below).
   - `sender_auth_level`: `result.sender_auth_level`
   - `extraction_mode`: `result.bill.extraction_mode`
   - `extractor_identity`: `result.bill.evidence[0].extractor_identity` (e.g., `"G1_STUB_EXTRACTOR"`)
   - `item_id`: `result.bill.item_id`

#### Accurate policy reason-code mapping specification

The existing `ProcessingResult` exposes only `bill`, `validation_outcome`, `policy_decision`, `sender_auth_level`, and `auth_evidence`. It does not contain a `policy_reason_codes` attribute, and its contract must not be modified.

The bill adapter derives `policy_reason_codes` through an explicit deterministic mapping based strictly on the verified policy inputs and outcomes:

1. **`policy_decision == PolicyDecision.PROCEED`:**
   - `policy_reason_codes = []` (empty list).
2. **`policy_decision == PolicyDecision.REVIEW_REQUIRED`:**
   - Construct an ordered list of reasons strictly from verified inputs:
     - If `result.validation_outcome == ValidationOutcome.REVIEW_REQUIRED`: append `"VALIDATION_REVIEW_REQUIRED"`.
     - If `result.sender_auth_level == SenderAuthLevel.UNAUTHENTICATED`: append `"UNAUTHENTICATED_SENDER"`.
     - If `result.sender_auth_level` is not in `{E1_PINNED_DKIM, E2_CHANNEL_ATTESTED}` and not `UNAUTHENTICATED`: append `"UNSUPPORTED_AUTH_LEVEL"`.
     - If both validation and sender authentication require review, both codes are included in order: `["VALIDATION_REVIEW_REQUIRED", "UNAUTHENTICATED_SENDER"]`.
   - If a specific reason cannot be determined reliably from available verified inputs, leave `policy_reason_codes` empty (`[]`) rather than inventing or guessing an unverified code.
3. **`policy_decision == PolicyDecision.BLOCK`:**
   - If `result.validation_outcome == ValidationOutcome.INVALID`: append `"VALIDATION_INVALID"`.
   - Otherwise: leave `policy_reason_codes = []` unless a specific verified blocking reason is established.

Do not invent detailed validation sub-codes that the existing validator does not provide (the validator returns only `ValidationOutcome`, without sub-reason codes).

**Persistence timing and `item_id` rule:**
`item_id` must be set only after `process_email()` returns successfully, because item persistence into the database completes inside that function. If `process_email()` raises an exception or fails before persistence completes, `item_id` remains `None`.

**Independence of assessment status and policy decision:**
`assessment_status` and `policy_decision` are independent boundaries:
- A valid bill can have an accepted assessment (`assessment_status = ACCEPTED`) while its policy decision requires review (`policy_decision = REVIEW_REQUIRED`, e.g., when `sender_auth_level == UNAUTHENTICATED`, resulting in `policy_reason_codes = ["UNAUTHENTICATED_SENDER"]`).
- An `ACCEPTED` assessment status indicates only that source parsing, data extraction, and deterministic validation passed; it never authorizes external execution or overrides policy restrictions.

Non-bill sources must use the generic assessment path and must not be forced into the `Bill` model.

Assessment status has these exact meanings:

- `ACCEPTED`: assessment completed and passed the applicable parsing, extraction, evidence, and deterministic validation checks. This does not authorize an external action.
- `REVIEW_REQUIRED`: the source cannot safely reach a definitive outcome, including malformed, contradictory, suspicious, or insufficiently supported content.
- `REJECTED`: the source is definitively ineligible under the applicable documented rules. Rejection must include reason codes.

Malformed, unsupported, contradictory, or suspicious sources must receive an explicit persisted assessment and reason codes. Adapter exceptions must be converted into structured review assessments rather than silently discarding sources. If persistence is unavailable, the source must remain recoverable and must not be reported as assessed.

### 4.2 Evidence compatibility

Existing bill extraction and validation continue to use `EvidenceReference` without modification. The existing validator `validate_bill()` and all existing bill fixtures remain backward compatible.

Generalized sources, multi-format adapters, and new G4 extractors use the `SourceEvidence` model defined in Section 3.3.

### 4.3 Assessment and policy separation

Assessment, extraction, deterministic validation, policy decisions,
owner authorization, and effect dispatch are separate boundaries.

An assessment result does not authorize an external action. No
extractor or assessment function may create approval tokens, consume
approval, submit payments, or dispatch external effects.

## 5. Autonomous loop integration contract

Lane B owns the autonomous loop.

The loop must use the existing processing and policy boundaries rather than reimplementing their safety decisions.

Required integration hooks:

| Hook                | Responsibility                                                                                                    |
| ------------------- | ----------------------------------------------------------------------------------------------------------------- |
| Input discovery     | Find eligible files in the configured inbox                                                                       |
| Content identity    | Compute SHA-256 for deduplication                                                                                 |
| Source processing   | Invoke the appropriate source adapter and processing pipeline                                                     |
| Non-payment effects | Create and dispatch only authorized calendar and digest effects through the separate non-payment effect interface |
| Owner review        | Include existing payment-intent status through a read-only interface; owner approval remains outside the loop     |
| Digest generation   | Produce a reviewable owner digest                                                                                 |
| Heartbeat           | Record loop health and progress                                                                                   |
| Audit               | Record processing, policy, extraction, and effect events                                                          |
| Budget enforcement  | Limit items, errors, and LLM calls per run                                                                        |
| Shutdown            | Stop cleanly and preserve recoverable state                                                                       |

The loop must isolate individual input failures. One malformed file must not terminate processing of unrelated files.

Repeated processing of identical content must not create duplicate work or duplicate effects.

The loop must support both one-shot execution and watch execution.

### 5.1 Absolute payment boundary

The autonomous loop has no authority to create, prepare, dispatch, modify,
approve, or execute payment effects.

The loop must never:

- Call `ToolGateway.prepare_payment()`.
- Create or modify payment effects.
- Issue payment approval tokens.
- Consume payment approval tokens.
- Submit payments.
- Retry uncertain payment submissions.
- Receive payment approval tokens or payment execution credentials.

Existing payment intents may be retrieved through an authorized,
read-only interface for owner review and digest generation.

The read-only payment-intent interface must not expose mutation methods,
approval tokens, or payment execution credentials to the loop.

Payment preparation, approval issuance, approval consumption, and payment
submission remain outside autonomous loop authority and under the existing
authenticated owner interface and payment gateway.

The non-payment effect repository and dispatcher must reject payment
effect types. Unknown effect types must fail closed.

### 5.2 Kill switch

The existing persistent kill switch is authoritative.

When the kill switch is `HALTED`:

- The autonomous loop must stop processing.
- No new effects may be dispatched.
- No new payment intents may be prepared.
- Watch mode must not resume work automatically.
- A reset requires the existing owner-confirmed reset process.

An unavailable or unverifiable kill-switch state must fail closed.

### 5.3 Loop interface and execution contract

The proposed shared interfaces are:

| Interface          | Required fields or behavior                                                                                  |
| ------------------ | ------------------------------------------------------------------------------------------------------------ | ------------------------------ |
| `LoopConfig`       | `inbox_path`, `max_items_per_run`, `max_errors_per_run`, `max_llm_calls_per_run`, `watch_mode`               |
| `LoopItemResult`   | `source_id`, `content_hash`, `status`, `reason_codes`, optional `assessment_id`, `effects_created`           |
| `LoopRunResult`    | `run_id`, `status`, `discovered`, `processed`, `skipped`, `failed`, `review_required`, `effects_created`     |
| `SourceProcessor`  | `discover_inputs`, `snapshot_source(source_path: Path) -> SourceSnapshot`, `compute_content_hash(snapshot: SourceSnapshot)`, `assess_source(snapshot: SourceSnapshot, db_path: str | Path)`, `is_already_processed` |
| `LoopRuntimeHooks` | `check_kill_switch`, `record_heartbeat`, `enforce_run_budget`, `process_single_input`                        |

Entry points:

- `run_once(config) -> LoopRunResult`
- `run_watch(config, stop_event=None) -> None`
- `stop_loop(run_id) -> None`

The loop must enforce item, error, and LLM-call budgets per run. Budget exhaustion must be recorded as an explicit run outcome, not treated as successful completion.

Before each new assessment and each external effect dispatch, check the persistent kill switch. A halted, unavailable, or unverifiable state prevents new work.

Each source must be isolated. Record failures and continue with unrelated sources unless a global safety failure, database failure, or audit-integrity failure requires stopping the run.

Source identity and content version are separate values. Persist a
stable source_id independently from content_sha256. A source version is
identified by the pair (source_id, content_sha256). The same source ID
with a different content hash is a new version and must not inherit the
previous version's assessment or processing result.

Acquire an immutable byte snapshot before assessment. Compute
content_sha256 over the exact bytes supplied to the adapter, and require
the adapter to consume that snapshot rather than reopen the mutable
original path. Verify that the source did not change while the snapshot
was being acquired. If snapshot acquisition detects a change, reject
that attempt, record a reviewable failure where persistence is
available, and acquire a fresh snapshot before reassessment.

All assessment records and effects derived from a source version must
reference the same source_id and content_sha256. Deduplicate repeated
processing of the same source version. Idempotency keys for effects must
be based on the logical operation and source version, not on a file path
alone. Identical bytes under different source IDs remain separately
identifiable sources; logical effect idempotency must prevent duplicate
operations where their business identity is the same.

Watch mode must support graceful shutdown and restart. An interrupted dispatch must be reconciled against its backend before another attempt. Never blindly repeat an uncertain operation.

Heartbeat and structured audit events must record run start, progress, completion, shutdown, budget exhaustion, errors, and recovery decisions.

The loop may create only explicitly authorized non-payment effects under Section 6. It must not prepare or queue payment effects, issue or consume payment approvals, or execute payments.

## 6. Effect type contract

### 6.1 Non-payment effect record and repository

Only these non-payment effect types are supported:

- `CALENDAR_REMINDER_CREATE`
- `DIGEST_WRITE`

Adding an effect type requires a reviewed contract change before
implementation. The repository and dispatcher must reject payment effect
types and all unknown types.

The proposed effect record is `NonPaymentEffect` with these fields:

| Field                      | Requirement                                                          |
| -------------------------- | -------------------------------------------------------------------- |
| `effect_id`                | Unique stable identifier                                             |
| `effect_type`              | `CALENDAR_REMINDER_CREATE` or `DIGEST_WRITE` only                    |
| `source_id`                | Stable originating source identifier                                 |
| `content_sha256`           | Content version from which the effect was derived, when applicable   |
| `idempotency_key`          | Stable key for the logical operation                                 |
| `payload`                  | Minimized, canonical request payload                                 |
| `payload_hash`             | SHA-256 of canonical serialized payload                              |
| `state`                    | `NonPaymentEffectState`                                              |
| `created_at`, `updated_at` | Persisted timestamps                                                 |
| `result`, `error`          | Structured outcome or failure information                            |
| `attempt_count`            | Number of recorded dispatch attempts                                 |
| `attempt_id`               | Current or most recent dispatch attempt identifier, nullable         |
| `dispatch_started_at`      | Persisted timestamp for the current or most recent attempt, nullable |
| `authorization_id`         | Reference to the authorization evidence, when the effect requires it |

Canonical payload serialization must be deterministic, use stable key
ordering, and encode as UTF-8. Persist only the minimum allowlisted data
needed to execute, reconcile, and audit the effect. Do not persist raw
source documents, credentials, approval tokens, or unnecessary personal
data.

The repository must enforce a database uniqueness constraint on
`idempotency_key`. Creating an effect with an existing key and the same
payload hash must return the existing effect without creating another
effect. Reusing a key with a different payload hash must be rejected and
recorded as an idempotency conflict. These rules must hold across process
restarts.

The exact state enum is:

- `PENDING`
- `DISPATCHING`
- `SUCCEEDED`
- `FAILED`
- `UNCERTAIN`

Allowed transitions are:

| Current state | Next state    | Required evidence                                                                            |
| ------------- | ------------- | -------------------------------------------------------------------------------------------- |
| `PENDING`     | `DISPATCHING` | Atomic dispatch claim acquired; attempt ID and start time persisted before external dispatch |
| `DISPATCHING` | `SUCCEEDED`   | Backend success verified                                                                     |
| `DISPATCHING` | `FAILED`      | Definitive failure confirmed                                                                 |
| `DISPATCHING` | `UNCERTAIN`   | Dispatch outcome cannot be determined                                                        |
| `UNCERTAIN`   | `SUCCEEDED`   | Reconciliation confirms backend success                                                      |
| `UNCERTAIN`   | `FAILED`      | Reconciliation confirms definitive failure                                                   |
| `UNCERTAIN`   | `PENDING`     | Positive evidence of non-execution and an explicitly authorized retry                        |

No other transitions are permitted. `SUCCEEDED` and `FAILED` are
terminal. They must never transition back to `PENDING` or `DISPATCHING`.
Absence of a response is not evidence that an operation failed.

The repository interface must support:

- `create_effect(effect)`
- `get_effect(effect_id)`
- `get_by_idempotency_key(idempotency_key)`
- `list_by_state(state)`
- `transition(effect_id, expected_state, new_state, ...)`

Transitions must use atomic compare-and-set semantics. The dispatch
attempt ID and start time must be persisted before an external dispatch
begins. The effect state transition and its corresponding audit event
must be committed consistently in the same SQLite transaction.

The dispatcher interface must provide `dispatch(effect_id)` and
`reconcile(effect_id)`. It must route only the two explicitly supported
effect types. Payment types and unknown types must be rejected by both
repository and dispatcher.

An effect in `UNCERTAIN` must be reconciled with its backend before any
retry. Returning to `PENDING` requires positive evidence that the
previous operation did not occur and an explicitly recorded authorized
retry.

### 6.2 Calendar reminder requirements

A `CalendarReminder` must carry:

- `uid: str`: deterministic calendar UID
- `title: str`: human-readable reminder title
- `description: str`: reminder description
- `start_at: datetime`: timezone-aware start datetime
- `end_at: datetime`: timezone-aware end datetime
- `timezone: str`: valid IANA timezone string
- `source_id: str`: primary originating source identifier (provenance)
- `reminder_id: str`: unique reminder item identifier
- `authorization_id: str`: reference to owner-configured authorization
- `contributing_source_ids: tuple[str, ...]`: ordered list of all sources contributing to this reminder
- `reminder_business_key: str`: derived deterministic business identity

Date-time values must be timezone-aware. The declared timezone must be
a valid IANA timezone, and each datetime's UTC offset must be consistent
with that timezone at the specified local date and time. Ambiguous
daylight-saving times and nonexistent local times require an explicit
resolution. They must not be guessed or silently normalized.

#### Calendar reminder idempotency and business key derivation

To guarantee deterministic idempotency across runs, sources, and restarts:

1. **Keep `source_id` as primary provenance:** Record which source triggered discovery, but do not allow `source_id` or extraction order to change the reminder's business identity.
2. **Derive `reminder_business_key` from a versioned canonical representation of:**
   - **Owner calendar scope:** (e.g. `"default"` or configured calendar identity).
   - **Normalized title:** title normalized using Unicode NFKC normalization, leading and trailing whitespace removal, internal whitespace collapsing, and casefolding, defined by the exact canonical operation:
     ```python
     normalized_title = " ".join(
         unicodedata.normalize("NFKC", title).split()
     ).casefold()
     ```
     The business-key derivation must use this exact canonical `normalized_title` value.
   - **Start instant in UTC:** canonical whole-second UTC representation (see timestamp precision contract below).
   - **End instant in UTC:** canonical whole-second UTC representation (see timestamp precision contract below).
   - **Declared IANA timezone string:** (e.g. `"Asia/Kolkata"` or `"UTC"`).

#### Timestamp precision and UTC normalization

The reminder business-key contract explicitly defines fractional-second handling and instant normalization:

1. **Whole-Second Precision Policy (Reject Fractional Seconds):**
   - Reminder start and end instants must be specified to whole-second precision.
   - If a datetime contains a non-zero microsecond component (`dt.microsecond != 0`), it must be **rejected before key generation** with a validation error (`INVALID_TIMESTAMP_PRECISION`).
   - **Silent truncation or rounding is strictly prohibited.** A fractional timestamp must never be silently truncated to whole seconds.
2. **Deterministic Canonical UTC Serialization:**
   - Both start and end datetimes must be timezone-aware. Naive datetimes are rejected.
   - Each datetime is converted to UTC (`dt.astimezone(timezone.utc)`).
   - The UTC instant is serialized in exact ISO 8601 whole-second format: `YYYY-MM-DDTHH:MM:SSZ` (e.g., `2026-11-29T04:30:00Z`).
3. **Timezone Equivalence:**
   - Equivalent timezone-aware instants representing the same physical moment (for example, `2026-11-29T10:00:00+05:30` and `2026-11-29T04:30:00Z`) normalize to the exact same canonical UTC representation (`"2026-11-29T04:30:00Z"`).
   - The declared local timezone string remains separately preserved in the `timezone` field of the business key dictionary.

#### Canonical business key serialization and key derivation

3. **Canonical JSON serialization:**
   Serialize the business fields with version header using canonical JSON v1 (`json.dumps(dict, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")`), then calculate its SHA-256 hex digest to produce `reminder_business_key`.
4. **UID and Idempotency Key derivation:**
   - Derive the deterministic calendar UID: `uid = f"rem-{reminder_business_key[:32]}"`.
   - Derive the non-payment effect `idempotency_key`: `idempotency_key = f"cal-{reminder_business_key}"`.
   - Source IDs, contributing source IDs, and extraction ordering must **never** influence `reminder_business_key`. Two identical reminder events discovered from different files or in different discovery orders produce the exact same business key and effect idempotency key.
5. **Read-before-write lookup and verification:**
   Before creating a calendar event, the backend must look up the deterministic UID and verify existing event fields:
   - If an event with that UID already exists and all fields match the expected reminder: return success without duplicate write (idempotent no-op).
   - If an event with that UID exists but its fields differ: flag the conflict as `REVIEW_REQUIRED` with reason code `CALENDAR_CONFLICT` and **do not overwrite** the existing calendar event.

#### Calendar authorization

Calendar creation requires verifiable authorization. Define a
`ReminderAuthorization` protocol with:

```python
class ReminderAuthorization(Protocol):
    def verify_authorization(
        self,
        authorization_id: str,
        source_id: str,
        reminder_id: str,
    ) -> bool:
        ...
```

The authorization must represent an explicit owner-authorized reminder
request or a previously approved reminder policy. The authorization
must be verified before a calendar effect becomes dispatchable. A false,
missing, or unverifiable authorization must fail closed and require
review.

Persist the authorization reference and its verification outcome with
the effect and audit record. This is a reference to existing owner or
policy authorization, not a new approval-token system. Source content
alone is never sufficient authorization.

The calendar backend contract must provide:

- `create_reminder(reminder)`
- `get_reminder(uid)`
- `verify_reminder(uid, expected_fields)`

Creation must look up the deterministic UID before writing. After creation, read the event back and verify its UID and expected fields.

A timeout after a potentially committed calendar write must result in
`UNCERTAIN`. Reconcile by looking up the deterministic UID before any
retry. Never report success based only on an attempted write.

The initial implementation may use a local ICS backend. Backend
capabilities and limitations must be documented; do not claim remote
calendar synchronization when only a local file is written.

### 6.3 Digest requirements

An `OwnerDigest` must include:

- `digest_id: str`
- `generated_at: str`
- `completed_items: list[dict]`
- `pending_reviews: list[dict]`
- `failed_operations: list[dict]`
- `pending_payment_intents: list[dict]`
- `authorization_id: str`

Pending payment intents are informational only. The digest must never
contain approval tokens, payment execution credentials, or unnecessary
sensitive data.

#### Digest authorization

Digest dispatch requires explicit owner-configured authorization.

Define a stable authorization reference and verification contract:

```python
class DigestAuthorization(Protocol):
    def verify_authorization(
        self,
        authorization_id: str,
        run_id: str,
        digest_id: str,
    ) -> bool:
        ...
```

The authorization must represent an explicit owner-configured digest
schedule or delivery destination policy.

Authorization must be verified before digest dispatch becomes possible (`PENDING -> DISPATCHING`).

Record the authorization reference (`authorization_id`) and its verification outcome in the effect record and in the audit trail.

Missing, false, or unverifiable authorization must fail closed and require review (`REVIEW_REQUIRED` outcome; effect remains undispatched).

Never infer authorization from source content. Source documents or emails cannot authorize generating or dispatching owner digests.

#### Digest generation and writing

The digest backend contract must provide:

- `generate_digest(run_id)`
- `write_digest(digest, destination)`
- `verify_digest(digest_id, destination)`

Digest content must be deterministic for the same persisted input
records and generation parameters. Separate reproducible digest content
from variable metadata such as `generated_at`. Repeated generation from
unchanged inputs and parameters must produce the same content hash and
stable digest identity.

Writes must use a stable digest identity and content hash, write to a
temporary file, and atomically replace only the intended destination.
Do not overwrite unrelated files.

The backend must verify the resulting file and digest identity before
the effect becomes `SUCCEEDED`. A failed or unverifiable write must
remain explicitly failed or uncertain, never reported as successful.

## 7. Audit integration

All G4 processing, assessment, loop, and effect paths must integrate
with the existing tamper-evident audit chain. Do not create a second,
independent audit chain.

### 7.1 Existing audit implementation and cryptographic compatibility

The existing audit API remains the foundation:

- `append_event(connection, db_path, *, entity_type, entity_id, event_type, previous_state=None, new_state=None, payload=None)`
- `verify_audit_chain(db_path)`

Preserve the exact existing algorithms and event-hash inputs.

The existing canonical serialization is canonical JSON v1:

`json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`

Encode the resulting string as UTF-8.

The existing cryptographic construction is:

- Payload digest: SHA-256 of the UTF-8 canonical JSON representation of
  the payload passed to `append_event()`.
- Event digest: SHA-256 of the UTF-8 canonical JSON representation of
  the existing event-data object.
- Event HMAC: HMAC-SHA-256 using the existing audit key over the ASCII
  hexadecimal event hash.
- Genesis hash: 64 zero characters.

The existing event-data object used for the event hash contains exactly:

- `sequence`
- `event_id`
- `occurred_at`
- `entity_type`
- `entity_id`
- `event_type`
- `previous_state`
- `new_state`
- `payload_hash`
- `previous_event_hash`

Do not add fields to this event-data object or otherwise change its
serialization or hash input. Do not change the existing algorithms,
key handling, event ordering, transaction behavior, or audit-head
semantics.

The algorithm identifiers used in new export metadata must be:

- `serialization_version`: `canonical-json-v1`
- `payload_hash_algorithm`: `sha256`
- `event_hash_algorithm`: `sha256`
- `hmac_algorithm`: `hmac-sha256`

These identifiers describe the existing implementation. They are
metadata and must not be inserted into the existing event-hash input.

The audit signing key remains external in the existing `.audit.key`
file. Never include, copy, or export that key.

### 7.2 Event content, privacy, and additive schema migration

New audit events must preserve enough structured information to explain
what happened without storing raw source content, credentials, or
unnecessary personal data.

The existing `audit_events` table contains:

- `sequence`
- `event_id`
- `occurred_at`
- `entity_type`
- `entity_id`
- `event_type`
- `previous_state`
- `new_state`
- `payload_hash`
- `previous_event_hash`
- `event_hash`
- `event_hmac`

The existing schema does not store original payload JSON.

Use an additive migration to add a nullable `payload_json TEXT` column
to the existing `audit_events` table. Do not rebuild the table or
rewrite historical records merely to add this column.

For new events, persist canonical JSON for a privacy-minimized,
explicitly allowlisted payload. Calculate `payload_hash` from exactly
the canonical UTF-8 JSON bytes persisted in `payload_json`. Retrieval
must validate that the stored JSON is canonical and that its SHA-256
matches `payload_hash`.

The allowlisted payload may contain applicable values such as:

- `actor`
- `source_id`
- `run_id`
- `effect_id`
- structured reason codes
- extraction mode and extractor identity
- minimized state-transition details
- authorization reference and verification outcome
- dispatch attempt identifier and reconciliation outcome
- safe error category and diagnostic code

Each event type must define its permitted payload fields. Do not
persist unrestricted caller dictionaries. Explicitly exclude raw
documents, email bodies, bank data, credentials, API keys, approval
tokens, session cookies, private keys, and unnecessary personal data.
Sensitive values must not be copied into error messages or diagnostic
fields.

The `payload_json` column is nullable because historical payloads were
never stored. Historical rows must remain NULL in this column. Never
reconstruct or invent historical payloads.

The additive migration must preserve every existing event row,
sequence number, event identifier, timestamp, payload hash, previous
event hash, event hash, HMAC, and the persisted audit head. Existing
chain verification must continue to pass without changing historical
hash inputs.

For historical events, retrieval and export must explicitly represent
payload JSON as unavailable. A NULL historical payload is not itself
corruption.

New event verification must check both the original event hash and,
when `payload_json` is present, its canonical form and payload hash.

### 7.3 Audit backend interface and transaction consistency

Provide an audit backend adapter over the existing implementation.

Its logical operations must include:

- `append_event(event)`
- `get_events(start_sequence, end_sequence)`
- `verify_chain()`
- `export_jsonl(destination)`

Event retrieval must preserve original sequence ordering and return
persisted data only. Range boundaries must be explicit and validated.

Appending must use the existing transaction-aware
`append_event(connection, db_path, ...)` implementation. A business
state transition and its required audit event must be committed in the
same SQLite transaction. Do not report the business operation as
successful if the required audit append or transaction commit fails.

For effect creation and state transitions, persist the effect mutation
and corresponding audit event atomically in the same database
transaction.

External calendar or filesystem operations cannot be made atomic with
the SQLite transaction. Their outcomes must instead be represented by
the non-payment effect state machine, including `UNCERTAIN` and backend
reconciliation.

An audit append failure must be explicit. Do not silently continue with
a successful business result when required audit persistence failed.

### 7.4 Required event coverage

Record structured events for at least:

- Source discovery and source-version deduplication.
- Source parsing success or failure.
- Source assessment outcome and reason codes.
- Extraction mode attempted and effective accepted mode.
- Evidence validation success or failure.
- Rules and LLM disagreement.
- Policy decision and sender authentication level.
- Loop start, heartbeat, stop, and runtime errors.
- Kill-switch checks and stop decisions.
- Budget exhaustion.
- Non-payment effect creation and state transitions.
- External dispatch attempts and reconciliation outcomes.
- Calendar authorization verification, creation, and read-back.
- Digest generation, writing, and verification.
- Audit migration and export outcomes where applicable.

Associate events with their run, source, and effect identifiers where
applicable. Preserve the distinction between attempted extraction modes
and the effective accepted extraction mode.

Audit payloads must follow the allowlist and minimization rules in
Section 7.2. A field being useful for debugging does not justify
persisting its sensitive value.

### 7.5 JSONL export and independent verification

Export audit records as UTF-8 JSON Lines, with one JSON object per line.

Each event record must identify itself with `record_type: "event"` and
preserve the original persisted fields required to reproduce and
verify the existing event chain:

- Sequence number, event identifier, and timestamp.
- Entity type, entity identifier, and event type.
- Previous and new states.
- Payload hash and previous event hash.
- Event hash and event HMAC.
- `payload_json` when persisted, otherwise an explicit unavailable
  representation.
- Serialization and cryptographic algorithm identifiers.

Do not omit failed events, renumber records, reorder events, or
reconstruct unavailable historical payloads.

The export must include a final `record_type: "manifest"` record.
The manifest is export metadata, not an audit event, and is outside the
existing event hash chain. It must include:

- Export schema version.
- Event count.
- First and last sequence numbers, or explicit empty values.
- Verified audit head hash.
- Serialization version.
- Payload hash algorithm.
- Event hash algorithm.
- HMAC algorithm.

The export must support independent structural and hash-chain
verification without access to the original database. Verification
must reconstruct the exact existing event-data object and canonical
serialization. Where `payload_json` is present, independently verify
its canonical form and payload hash.

Structural and SHA-256 hash-chain verification do not establish HMAC
authenticity. HMAC verification requires the configured audit key.
Never embed or export that key. Report hash-chain verification and
HMAC verification as distinct results.

The exporter must obtain events and audit state from one consistent
read-only SQLite snapshot. Verification, event count, sequence range,
and head hash must all refer to that same snapshot. Do not verify using
a separate database connection and then export a different snapshot.

Write the complete export to a temporary file in the destination
directory. Serialize all records, verify the generated file, append
and verify the manifest, and calculate the final file SHA-256 before
publishing it. Publish with an atomic replacement only after all checks
succeed. A failed export must not replace an existing valid export.
Clean up temporary files on failure.

The export operation must not modify the original audit history,
event rows, sequence numbers, hashes, HMACs, or persisted audit head.

The logical export result must expose:

- `destination`
- `event_count`
- `file_sha256`
- `chain_verified`
- `hmac_verified`, with an explicit unavailable or unverified state
  when the configured key is not available to the verifier

The file SHA-256 is calculated over the complete published JSONL file
and returned separately from the file. Do not include the file's own
SHA-256 inside the same file, which would create a self-reference.

### 7.6 Startup verification and failure behavior

On startup, verify the existing audit chain before enabling autonomous
processing or external effect dispatch.

If verification fails, fail closed:

- Do not start or resume the autonomous loop.
- Do not dispatch calendar or digest effects.
- Do not modify or repair the existing audit history automatically.
- Report the verification failure through a safe diagnostic path.

An audit database or audit-write failure during processing must be
reported explicitly. A business operation must not be marked successful
when its required audit record was not durably committed.

Export verification must also be possible from exported JSONL records
without relying on the original database. Missing historical payload
JSON must remain explicitly unavailable, not treated as corruption by
itself.

## 8. Ownership boundaries

### Lane A

Owns:

- G4.4 Trap Pack source adapters and evaluation.
- G4.5 structured extraction, replay, live mode, and evidence validation.
- G4.9 sender identity and Unicode hardening.

Lane A must not independently modify Lane B's autonomous loop or non-payment effect implementation.

### Lane B

Owns:

- G4.3 autonomous loop.
- G4.6 calendar reminder and digest backends.
- G4.7 sandbox failure and chaos behavior.
- G4.8 audit completeness and export.

Lane B must not independently change Lane A's extractor or Trap Pack adapter contracts.

### Shared changes

Changes to shared models, audit schemas, processing signatures, or effect interfaces require agreement before implementation.

If an implementation conflicts with this document, stop and resolve the contract first. Do not silently introduce incompatible interfaces.

## 9. Required safety invariants

1. Source content is always untrusted data.
2. Extraction never grants authority.
3. Unsupported input produces explicit review, not fabricated success.
4. Evidence must be traceable to the original source.
5. LLM output must be independently checked.
6. The autonomous loop has no authority to prepare or modify payment effects, issue or consume payment approval, or execute payments. All payment preparation and execution remain outside the loop and behind the existing gateway and explicit owner authorization.
7. The autonomous loop never issues or consumes payment approval.
8. Duplicate input must not create duplicate effects.
9. Kill-switch `HALTED` prevents further loop work.
10. Audit failures and uncertain outcomes must fail closed.
11. Every extraction and assessment records its mode and provenance.
12. Failed operations must never be reported as successful.

## 10. Implementation and acceptance rule

This contract is a design boundary, not evidence of implementation.

Before merging a lane:

- Its implementation must satisfy the relevant sections.
- Tests must cover normal, malformed, hostile, duplicate, and failure cases.
- Existing payment and approval tests must remain green.
- The full test suite must pass.
- CI must pass on both supported operating systems.
- The other lane's ownership boundary must remain intact.

Any proposed contract change must be documented and reviewed before
dependent implementation proceeds.

### 10.1 Five mandatory STOP outcomes

The autonomous loop must expose these exact STOP reason codes. They are
distinct fail-closed outcomes, not ordinary per-source errors.

| STOP reason                    | Trigger                                                          | Required behavior                                                                                                                                                                          |
| ------------------------------ | ---------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------------ |
| `STOP_KILL_SWITCH`             | The persistent kill-switch state is `HALTED`.                    | Stop the current run. Do not begin another source assessment or external dispatch. Preserve already persisted work and effect states.                                                      |
| `STOP_KILL_SWITCH_UNAVAILABLE` | The loop cannot read or verify the persistent kill-switch state. | Fail closed. Do not begin or continue source assessments or external dispatches that require the check. Preserve recoverable state and report the availability failure.                    |
| `STOP_AUDIT_VERIFICATION`      | Startup audit-chain verification fails.                          | Do not start or resume the loop. Do not dispatch calendar or digest effects. Do not repair or rewrite the audit history automatically.                                                     |
| `STOP_AUDIT_FAILURE`           | A required audit append or audit persistence operation fails.    | Stop the affected processing or dispatch path. Do not report the associated operation as successful. Preserve recoverable state and prevent further operations that require durable audit. |
| `STOP_DATABASE_FAILURE`        | A required database read, write, transaction, or commit fails.   | Stop operations that require persistence. Do not continue with unpersisted assessments, effect transitions, or dispatch claims. Preserve recoverable state where possible.                 |

Every STOP outcome must be recorded with its reason code and safe
diagnostic details whenever the required persistence mechanism is
available. A failure of that persistence mechanism must not be hidden or
misreported as a successful STOP audit record.

A STOP outcome must prevent the prohibited subsequent operations defined
in its row. The loop must not automatically clear a persistent kill
switch, bypass failed audit verification, retry unavailable database
operations indefinitely, or resume merely because a process restarts.
Recovery requires the underlying condition to be explicitly re-established
and the applicable startup and safety checks to pass.

### 10.2 G4.7 failure and recovery acceptance

Use isolated temporary databases, test inboxes, and fake or sandbox
backends. Never use real payment credentials or execute real payments.

The failure and recovery suite must cover:

- Malformed input and unsupported source types.
- Duplicate source discovery and repeated processing.
- Source content modified during processing.
- Database unavailable during source assessment.
- Database failure during non-payment effect creation.
- Crash after effect creation but before dispatch.
- Crash after dispatch begins.
- Timeout after a potentially successful external write.
- Audit append or verification failure.
- Kill switch activated during processing.
- Run or item budget exhaustion.
- Watch-loop interruption and restart.
- Calendar duplicate prevention across restart.
- Digest write failure.
- JSONL export failure.

Acceptance assertions:

- One malformed source must not prevent independent sources from
  being processed.
- Duplicate discovery must not create duplicate assessments or effects.
- A source changed during snapshot acquisition must not be assessed
  from that invalid snapshot. The acquisition failure must remain
  reviewable and a fresh snapshot must be acquired before reassessment.
- A source changed after successful snapshot acquisition may be assessed
  only from the captured immutable bytes and their matching content hash.
  A later discovery of different bytes is a new source version.
- No adapter may reopen the mutable original path for an assessment that
  already has an acquired snapshot.
- Database and audit failures must be explicit and must not produce
  false successful outcomes.
- An effect created before a crash must be recovered from persisted
  state rather than recreated.
- An interrupted dispatch must be reconciled before another dispatch.
- A timeout after a potentially committed write must produce
  `UNCERTAIN` until backend evidence resolves it.
- A digest write failure must never be reported as success.
- `HALTED` must prevent new assessments and external dispatches.
- Restart must inspect and reconcile persisted in-flight effects.
- Budget exhaustion must produce an explicit run outcome.
- Each of the five defined STOP outcomes must have a deterministic
  test proving that processing or dispatch stops as required.

### 10.3 G4.8 audit and export acceptance

Tests must verify:

- Existing audit records remain valid after schema migration.
- Existing event sequence numbers, hashes, HMACs, and audit head
  remain unchanged by migration.
- New events persist canonical payload JSON and matching payload hashes.
- Historical events without payload JSON remain explicitly unavailable.
- Event retrieval preserves original sequence ordering.
- Audit append failures prevent the associated operation from being
  reported as successful.
- Startup verification failure prevents autonomous processing and
  external effect dispatch.
- JSONL export includes every persisted event without renumbering.
- The final export manifest contains the event count, sequence range,
  and verified audit head hash.
- The exported file's SHA-256 is independently reproducible.
- Structural and hash-chain verification can be performed using the
  exported records without the original database.
- HMAC verification uses the configured verification key without
  embedding that key in the export.
- Export failure is explicit and does not modify the original audit
  history.

A lane is not complete merely because its implementation exists.
Acceptance requires passing tests, persisted evidence, and the full
repository test suite.

## 11. Remaining unresolved decisions

The following operational and environmental questions remain pending external clarification and do not block interface contract adoption or initial lane implementation:

1. **Organiser clarification on Trap Pack cross-track scope:** Clarification from Agentware hackathon organisers on whether the 16 cross-track inputs are scored directly for the Life Admin track or evaluated as broader security benchmarks remains pending.
2. **Live LLM provider selection and configuration:** G4.5 implementation prioritizes offline `REPLAY` and `RULES_ONLY` modes first. The specific external LLM SDK, API credentials, and runtime model version for optional `LIVE_LLM` mode will be agreed before live external network mode is enabled.
3. **Artifact storage paths:** Standard local filesystem directory locations for generated `.ics` calendar files and owner digest reports (e.g. defaulting to `$COSIGNER_HOME/calendar/` and `$COSIGNER_HOME/digests/`) will be finalized during Lane B's G4.6 task specification.
