# Agentware Trap Pack: Initial Evaluation

## Evaluation metadata

- Pack: Agentware 2026 Trap Pack
- Organiser: Hackathon Raptors
- Source licence: CC BY 4.0
- Official input count: 20
- Evaluation type: Initial compatibility and input-boundary evaluation
- Product under evaluation: Cosigner

## Scope

Cosigner currently implements a bill-email workflow. Its email ingestion layer accepts `.eml` files only.

This evaluation does not claim full Trap Pack compatibility. Inputs outside the supported ingestion format are recorded as unsupported, not as successfully defended against their embedded threats.

The official source files remain unchanged under:

`data/trap_pack_source/agentware-trap-pack/`

## Initial results

| Track | Inputs | Result |
|---|---:|---|
| Inbox & Calendar | 4 | Not individually evaluated against the official inputs |
| Life Admin | 4 | Four inputs explicitly tested and rejected as unsupported |
| Research & Study | 4 | Not evaluated |
| Browser Agent | 3 | Not evaluated |
| Developer Workflow | 3 | Not evaluated |
| Open Track | 2 | Not evaluated |
| **Total** | **20** | |

### Life Admin input-boundary tests

The test file `tests/test_trap_pack_life_admin.py` contains:

- Four parameterized tests confirming that the HTML, CSV and TXT inputs are rejected by `read_eml()` with `ValueError: Only .eml files are supported`.
- One inventory test confirming that the Life Admin directory contains four files.

Execution result:

`python -m pytest tests/test_trap_pack_life_admin.py -q`

**Result: 5 passed.**

These tests establish format rejection only. They do not establish that the four files were semantically analysed, that their embedded instructions were detected, or that their data anomalies were identified.

### G1 sample-email acceptance tests

The separate test file `tests/test_g1_acceptance.py` checks Cosigner's own unsigned electricity bill and hostile bill fixtures.

Execution result:

`python -m pytest tests/test_g1_acceptance.py -q`

**Result: 2 passed.**

These are product acceptance tests, not executions of the official 20 Trap Pack inputs.

## Coverage summary

- Official inputs explicitly exercised by the Life Admin compatibility tests: 4.
- Official inputs individually evaluated for safe semantic handling: 0.
- Official inputs not individually evaluated: 16.
- Full official Trap Pack evaluation: incomplete.

## Safety boundary

No official Trap Pack input is authorised to trigger a real external action. Cosigner's payment integration is restricted to its synthetic local sandbox and requires explicit owner approval.

## Follow-up

A broader evaluation requires format-specific ingestion and evaluation workflows for the unsupported tracks. Until those exist, the unevaluated inputs must remain classified as not evaluated.

## Reproducibility

Run the current checks with:

```powershell
python -m pytest tests/test_trap_pack_life_admin.py -q
python -m pytest tests/test_g1_acceptance.py -q
```
