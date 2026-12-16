# Phase 2 - FEASIBILITY ASSESSMENT (EARLY GATE) -> delegate to `mcu-feasibility-assessor`

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 2`).

Before investing effort in labeling, config generation, or code, decide whether the port is even
feasible. DELEGATE this phase: activate the `mcu-feasibility-assessor` skill, which builds the
REQUIRED-vs-AVAILABLE resource envelope (flash, RAM/SRAM + external memory, pins/GPIO, peripheral
instance counts, special features, voltage) from real artifacts and writes
`./output/feasibility.md` with a FEASIBLE / FEASIBLE-WITH-MITIGATIONS / INFEASIBLE

verdict. It STOPS and warns the user on a hard blocker (continue-degraded / mitigate / abort).
`feasibility.md` must carry the verdict as its own line (`Verdict: FEASIBLE`, or a `## Verdict`
heading followed by `FEASIBLE`, `FEASIBLE WITH MITIGATIONS` or `INFEASIBLE`): `phase.end --phase 2`
is blocked until `journal.py` finds that line, and `journal.py artifact-check --phase 2` shows what
it sees.

Gather the AVAILABLE side (target NXP board/SoC flash, RAM, pin/GPIO counts, peripheral instance
counts, voltage, special features) from the target board's HARDWARE INVENTORY (Phase 1) - the
schematic/BOM/netlist show what is actually populated on the board, plus any declared
`additional_hardware` (shields/breakouts/etc.) that extends it - alongside the EVK SDK board files
and `TARGET_DOCS`, and cross-checked against the `chipdocs` MCP server (the authoritative NXP
reference for SoC-level numbers). A part the SoC supports but the board does not populate/route is
NOT available. Never guess a capacity: look it up in the board docs / `chipdocs`, or say so and ask.
The assessor itself first identifies and verifies the target part/board through `chipdocs`, queries
it per dimension, and records a "Verified target" header and a `Source` column in `feasibility.md`.
If `chipdocs` is unreachable it continues with the docs set and SDK and marks those facts "NOT
confirmed via chipdocs" (rule 15 disclosure); carry that disclosure forward to the Phase 4 plan.

For the AVAILABLE-side MEMORY numbers, the `mcuxpresso-tools` MCP server (when available) gives
real, authoritative figures without hand-parsing: `mcuxpresso_openLinkerScript` surfaces the target
board's memory regions, and `mcuxpresso_openImageInfo` (on a built reference example) breaks down
image size + per-section memory + stack usage. Prefer these over eyeballing a `.map`.

When it returns: on INFEASIBLE that the user declines to work around, early-exit per CRITICAL
RULE 1. Otherwise fold every confirmed shortfall into the Phase 4 manifest's `capability_gaps`
(so it is not re-assessed) and continue to Phase 3.
