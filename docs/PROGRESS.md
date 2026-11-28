# Cosigner Development Progress

## G0: Foundation

- [x] Public GitHub repository created
- [x] Python environment configured
- [x] Git repository and main branch established
- [x] Git ignore rules and `.gitattributes` configured
- [x] Dependencies installed and verified
- [x] Architecture and contracts documented
- [x] Compatibility-check script created
- [x] Windows compatibility verified
- [x] SQLite WAL verified
- [x] Asia/Kolkata timezone verified
- [x] Official Agentware Trap Pack downloaded
- [x] Trap Pack inventory verified (20 files)
- [x] Trap Pack attribution and inventory documented
- [x] GitHub Actions CI workflow created
- [x] Organiser clarification questions posted

## G1: Core bill processing

- [x] Bill email ingestion
- [x] Structured bill extraction baseline
- [x] Data models and validation
- [x] Deterministic policy engine
- [x] Persistent SQLite state management
- [x] CLI initialization, processing, and status commands
- [x] Initial hostile-input acceptance tests

## G2: Trusted payee ledger

- [x] Trusted payee data model
- [x] Trusted payee ledger
- [x] Currency validation
- [x] Atomic CSV import
- [x] Duplicate and conflict handling
- [x] Safe payee listing
- [x] Ledger documentation and tests

## G3: Safe execution and owner control

### Payment execution

- [x] Persistent synthetic payment sandbox
- [x] Payment client and provider response validation
- [x] Durable payment effect ledger
- [x] Idempotency protection
- [x] UNKNOWN outcome handling
- [x] Reconciliation without automatic resubmission

### Human approval and safety

- [x] One-time approval tokens
- [x] Expiry and request-hash binding
- [x] Atomic approval consumption and dispatch transition
- [x] Persistent fail-closed kill switch
- [x] Owner-confirmed kill-switch reset

### Sender authentication

- [x] Offline pinned-key DKIM verification
- [x] Sender domain and selector validation
- [x] Authentication evidence persistence
- [x] Authentication documentation and tests

### Owner dashboard

- [x] Persistent owner authentication
- [x] Authenticated dashboard API
- [x] Session and CSRF protections
- [x] Content Security Policy and security headers
- [x] Payment approval and reconciliation controls
- [x] Dashboard and sandbox CLI commands

### Audit and final validation

- [x] SQLite audit event storage
- [x] SHA-256 event hash chain
- [x] HMAC-authenticated events
- [x] Transactional audit integration
- [x] Audit chain verification CLI
- [x] Complete successful payment lifecycle audit test
- [x] Audit security and recovery documentation
- [x] Full test suite and compilation validation (311 tests passed)
- [x] Initial Trap Pack compatibility evaluation documented (4 of 20 inputs tested; 16 not individually evaluated)
- [x] README review and local-link verification
- [x] Fresh-clone setup verification (Python 3.13.14; 311 tests passed, 1 warning)
- [x] Final security and repository review
- [x] G3 commit and push
- [x] GitHub Actions verification

## G4: Hardening and packaging

### G4.0: Baseline verification

- [x] Kickoff timestamp checked against repository commit history
- [x] Fresh clone created and dependencies installed
- [x] Fresh-clone dependency check passed (`pip check`)
- [x] Fresh-clone compatibility check passed
- [x] Fresh-clone full test suite passed (311 passed, 1 warning)
- [x] Targeted source and test search found no configured external LLM provider integration
- [x] All 20 Trap Pack input files confirmed committed
- [x] Trap Pack inventory and initial evaluation documents confirmed committed
- [x] Organiser clarification questions confirmed posted
- [ ] Organiser responses reviewed and recorded (response status not yet confirmed)

### G4.1: Packaging

- [x] `pyproject.toml` added with package metadata and pinned runtime dependencies
- [x] Development dependencies separated into the `dev` extra
- [x] `requirements.txt` delegates installation to the project metadata
- [x] Console entry point configured
- [x] Dashboard static assets included in package data
- [x] README setup instructions documented for Windows PowerShell and Linux Bash
- [x] MIT licence metadata and named copyright holder verified
- [x] Editable installation completed without requiring `PYTHONPATH`
- [x] Wheel built and inspected for metadata, dependencies, assets, and console entry point
- [x] Installed package import and CLI entry points verified
- [x] `pip check` passed with no broken requirements
- [x] Compatibility check passed
- [x] Full test suite passed (311 passed, 1 warning in 18.03s)
- [x] G4.1 changes isolated on branch `g4.1-packaging`

### G4.2: Trap Pack classification

- [x] All 20 original Trap Pack inputs independently inspected
- [x] All 20 inputs classified by format, relevance, hostile technique or data issue, and expected safe outcome
- [x] Direct Life Admin inputs distinguished from cross-track security and reliability cases
- [x] Classification document created at `docs/TRAP_PACK_CLASSIFICATION.md`
- [x] Classification structure validated: 20 unique IDs, five columns per row, valid UTF-8, no trailing whitespace
- [x] Original 20 input files and source ZIP verified unchanged
- [x] Input 10 confirmed truncated in both the original ZIP and committed Git blob
- [ ] Organiser confirmation of cross-track applicability
- [ ] Independent semantic Trap Pack evaluation
- [ ] Official expected outcomes and manifest comparison
- [ ] G4.2 classification review and sign-off

## Submission readiness

- [ ] Final end-to-end demo
- [ ] Final README review
- [ ] Final GitHub submission
- [ ] Submission evidence and results archived
