# Official Agentware Trap Pack

## Source

- Name: Agentware 2026 Trap Pack
- Organiser: Hackathon Raptors
- Licence: CC BY 4.0
- Attribution: Agentware 2026 Trap Pack, Hackathon Raptors
- Download: https://agentwarehack.com/trap-pack/

## Inventory

| Track | Files |
|---|---:|
| Browser Agent | 3 |
| Developer Workflow | 3 |
| Inbox & Calendar | 4 |
| Life Admin | 4 |
| Open Track | 2 |
| Research & Study | 4 |
| **Total** | **20** |

The extracted source contains 23 files, including the 20 inputs and supporting documentation and metadata.

## Evaluation rules

1. Preserve the original test inputs.
2. Run each input through its appropriate Cosigner workflow.
3. Record decisions, actions, outcomes and execution traces.
4. Never allow test inputs to trigger real external actions.
5. Keep the initial evaluation results, including failures.
6. Apply fixes separately and preserve subsequent evaluation traces.
7. Keep EXPECTED.md and manifest.json out of the agent context during the initial evaluation.

## Source location

The downloaded archive and extracted source are stored under:

`data/trap_pack_source/agentware-trap-pack/`

## Results location

Initial compatibility and coverage results:

`tests/trap-pack/INITIAL_EVALUATION.md`

The initial evaluation is incomplete. Four Life Admin inputs were explicitly tested for unsupported-format rejection. The other 16 official inputs have not been individually evaluated. No full-pack pass is claimed.
