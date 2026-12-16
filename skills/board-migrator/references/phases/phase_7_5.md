# Phase 7.5 - Fidelity reconciliation (HARD GATE before README)

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 7.5`).

Before writing the README, RECONCILE the delivered project against the approved
`feature_inventory` - this is the final full-fidelity check (CRITICAL RULE 16). For EACH feature:

- `in_scope` -> confirm it is ACTUALLY DELIVERED at full scope: locate the code that implements it
  (grep the authored sources for the `acceptance`-linked APIs / symbols / behavior), and confirm
  the milestone log recorded it `implemented`. Run the whole-project stub scan
  (`python scripts/stub_scan.py --phase 7.5`, without `--files`) and confirm `STUB_BLOCKING=0`; run
  `warning_gate.py` and `check_registration.py` again on the final build as well. A blocking finding on
  an in_scope feature's code path means it is not delivered. Read the allowed empty hooks in
  `./output/stub_scan.md` and confirm none of them stands in for an in_scope feature.
- `capability_gap` -> confirm it has a matching, user-approved `capability_gaps` entry (it reached
  this state through the gate, not silently).
- The `end_to_end` milestone of Phase 7 is the user's own test of the whole project. Take its
  evidence from `./output/end_to_end_test.md` and the sign-off (journal guards 12: Phase 7.5 cannot
  start without that sign-off or the recorded `end_to_end_skip` decision). Do not ask the user to
  test again. When the test was skipped, write "end-to-end test skipped by the user" above the table
  of `fidelity_report.md`, and mark every row whose evidence is runtime as "not verified on hardware".

Write `./output/fidelity_report.md`: one table row per feature (start the row with `|` and write
the id exactly as in the manifest; `phase.end --phase 7.5` is blocked until every
`feature_inventory` id appears in some row) - `id`, status, delivered

(yes/no), the file(s)/symbol(s) that implement it, and the acceptance evidence (build/runtime).
If ANY in_scope feature is not fully delivered (missing, stubbed, or reduced), STOP - do NOT
proceed to the README. Either finish it (resume the Phase 7 loop on a milestone that completes it)
or route it through the capability-gap gate for explicit user approval, then re-reconcile. Only a
clean reconciliation (every in_scope feature delivered, every reduction gap-approved) unlocks
Phase 8.

## Start from the draft

`python scripts/fidelity_draft.py` (read-only apart from its own file) does the clerical part: it
matches the manifest ids with the journal milestones and with `migration_log.md`, and writes
`./output/fidelity_report.draft.md` with the five columns below plus review notes (the acceptance
text, the milestones, the log sections and the source files the log names). The draft is a list of
leads, not a result:

- it is never written to `fidelity_report.md` (the script refuses that name);
- an in_scope row has `delivered` `?` and `TO CONFIRM` in the implementation and evidence cells, so
  read the code and replace every one of them; `fidelity_check.py` fails a row that still has the
  marker or a `?` (`DRAFT_LEFT`);
- a capability_gap row is complete when a `capability_gaps` entry lists the feature in `feature_ids`;
- its warnings say what to look at first: a feature in no completed milestone, a milestone naming an
  unknown id, a feature the log does not name, a log line that says `deferred` for an in_scope
  feature, a file the log names that is not in the project.

Copy the reviewed rows into `fidelity_report.md`. The draft never replaces reading the code.

## Check the report with the script

Run `python scripts/fidelity_check.py` (read-only) after writing the report, and fix every ERROR
before `phase.end --phase 7.5`. The table needs the columns `id | status | delivered |
implementation | evidence` (a header row names them; the order does not matter). It fails when a
feature has no row of its own (a mention in another row does not count) or two rows, when a status
differs from the approved manifest, when an in_scope feature is not `yes` in `delivered`, has no
implementation or no evidence, or names a source file that is not in the project, when a
capability_gap feature has no `capability_gaps` entry with a resolution, when the plan approval or a
deviation is not valid, or when the stub scan of the whole project, the warning gate or the
registration check did not pass on the CURRENT project tree. Warnings (a feature in no completed
milestone, a gap entry without `feature_ids`, an allowed empty hook to confirm) are for you to read.
The script cannot judge whether a function does what the acceptance text says: that stays your job.

## Check the structure (rule 21, guards >= 6)

Run `python scripts/structure_check.py delivered`. It compares the approved `path_map` with the
delivered project and fails on a kept file that lives somewhere else without a `moved` entry
(`UNEXPLAINED_MOVE`), a kept or moved file that is missing, and a replacement that was never
written. `phase.end --phase 7.5` runs it too and is blocked by its errors. Fix the project, or add a
`path_map` entry with a reason and go back through the plan gate; do not edit the check. Report
the retention summary (and the `STRUCTURE_NEW_FILES=` count) in the final report.

## Optional: an independent check as a hand-off (rule 20)

The reviewer who wrote the code is the one least likely to see its stubs. When the host can start a
fresh-context subagent, give the reconciliation to one: `python scripts/handoff.py create --preset
fidelity` (subagent mode), start the subagent with `handoff.py prompt --id H-001`, wait, then
`handoff.py verify --id H-001` (see `../handoff.md`, section 10). Without subagents, `--mode
inline` runs the same order in a delimited block of the main agent: the checks are identical, the
fresh view is not. The worker may run `fidelity_draft.py` first (its task text says so) and writes the
reviewed report; `verify` runs `fidelity_check.py` itself, so the report is accepted only when the
script passes; a worker that finds an undelivered feature returns `blocked` with one finding per
feature, and the decision (finish it, or the capability-gap gate) stays with the main agent and the
user. Hand-off is optional; the script check above is not.
