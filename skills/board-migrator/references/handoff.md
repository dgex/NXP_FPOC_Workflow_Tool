# board-migrator - Hand-off protocol (rule 20)

A hand-off gives a bounded piece of work to a WORKER and takes the result back only after a
script has checked it. The worker is either a fresh-context subagent (when the host has them) or
the main agent itself, working inline inside a delimited block. Both use the same work order,
the same result file and the same checks.

Why: a worker with a fresh context gives an independent view (for example the Phase 7.5 fidelity
check), and a bounded order keeps the main context small. What it must never do is move a
decision, an approval or a gate away from the main agent.

Tool: `scripts/handoff.py` (this file is its manual). Journal side: `scripts/journal.py --actor`
(see `references/journal_and_memory.md`, section "Actors and hand-offs").

## 1. When to hand off, when not to

Hand off (phases 1, 2, 3, 6, 7, 7.5 only) when the task is read-mostly and checkable:

- Phase 1: read one part of a large documentation set and write the findings into a file.
- Phase 2: compute the REQUIRED-vs-AVAILABLE envelope for one dimension.
- Phase 3: label one folder of the source tree.
- Phase 6: derive the `pin_info` rows for one peripheral.
- Phase 7: write the evidence of a runtime check; never integrate or flash through a worker.
- Phase 7.5: the fidelity check, with a fresh view of the delivered project (the first user of
  this contract; section 10).

Never hand off: phase 0, 4, 5, 8, 9; every question to the user; every decision, assumption,
approval, phase event and milestone event; flashing, erasing or resetting a device. These stay
with the main agent because they need the user or change the run.

## 2. The five commands

All commands take `--out <output dir>`. The main agent runs them (a worker actor is refused
with exit code 5).

| Command | What it does |
|---------|--------------|
| `create --worker NAME --phase P --task TEXT [--mode subagent\|inline] [--input PATH ...] [--allow GLOB ...] [--expect PATH ...] [--forbid TEXT ...] [--decision TOPIC ...] [--minutes N] [--artifact-gate] [--check fidelity_check] [--supersedes H-001]` | Writes `handoffs/H-NNN/work_order.json` and `prompt.md`, takes a snapshot of every file under `output/`, journals `handoff.open` |
| `create --preset fidelity [--mode subagent\|inline]` | The same, with worker, phase 7.5, task, inputs, write scope, expected output and both checks filled in (section 10) |
| `prompt --id H-001` | Prints the text to give the worker (inline mode: wrapped in `=== BEGIN WORKER BLOCK ... ===` / `=== END WORKER BLOCK ... ===`) |
| `verify --id H-001` | Checks the result and journals `handoff.close` with the outcome |
| `abandon --id H-001 --reason TEXT` | Closes an open hand-off the main agent no longer wants (reason: 8 characters or more) |
| `status [--id H-001]` | Lists the hand-offs |

Rules of `create`:

- The phase must be delegable and in progress (`phase.start` recorded, `phase.end` not yet).
- Only ONE hand-off is open at a time. Verify or abandon the open one first.
- `--input` paths get a SHA-256 in the order (a folder gets one hash over its files). Give the
  worker the inputs it needs and nothing more.
- `--allow` globs are relative to `output/` (`*` stays inside one folder, `**` crosses folders).
  The result file, and every `--expect` file, is always allowed. A path with `..`, an absolute
  path or a drive letter is refused.
- `--decision TOPIC` copies the latest recorded answer of that topic into the order
  (`context_decisions`), because a worker has no chat history.
- `protected_paths` is filled by the script: the order and prompt, every file bound to the plan
  approval (layer map, manifest, effective guidelines), and every preserved file carried in by
  `carry_in.py`. A pattern in `--allow` never overrides a protected path.
- `--artifact-gate` makes `verify` also run the artifact checks of the phase (the same checks as
  `journal.py phase.end`) on a `done` result. Use it whenever the worker writes the phase artifact.

Exit codes of `verify`: 0 accepted; 1 rejected; 8 the worker needs a user decision; 9 the worker
is blocked; 3 validator missing (`pip install jsonschema`); 4 journal damaged; 5 worker actor.

## 3. What `verify` checks (and what it does not trust)

1. `work_order.json` and the snapshot are byte-identical to what was journaled at `create`.
2. `result.json` exists and is valid against `handoff_result.schema.json`, and agrees with the
   order (right id, outputs inside the write scope, every expected output listed).
3. Every output path exists and its hash is recomputed. A claimed hash that differs is a violation.
4. The files on disk are compared with the snapshot: any file added, changed or removed outside
   `allowed_write_paths`, or inside `protected_paths`, is a violation.
5. The journal events written since `handoff.open` are audited: a worker actor may only have written
   `artifact.write`, `note` and `error` events; any other event from the worker, and any privileged
   main-agent event while a subagent was working (decision, approval, phase or milestone event), is a
   violation.
6. The time budget is a warning only.
7. With `--artifact-gate`, the phase artifact checks run on a `done` result.
8. With `--check fidelity_check`, `scripts/fidelity_check.py` runs on a `done` result (section 10).

The worker's own summary, its findings and its "I checked it, it passes" are NEVER used as
evidence of success. They are shown to the main agent after the checks, not instead of them.

## 4. Subagent procedure (the host can start a fresh-context worker)

1. `handoff.py create --mode subagent ...` and note HANDOFF_ID and PROMPT.
2. Start the subagent with the text of `handoff.py prompt --id H-001` (or just the path of
   `prompt.md` when the host lets a subagent read files). Give it no chat history.
3. Wait for the subagent to finish. Do not record decisions, approvals or phase events meanwhile.
4. `handoff.py verify --id H-001`.
5. `accepted`: read `result.json`, then continue the phase. Findings are still subject to rules
   15 and 16: an NXP hardware fact in a finding is confirmed through `chipdocs` before it goes
   into a manifest or report.
6. `rejected`: tell the user what was violated. Revert what is out of scope, then create a new
   hand-off or do the work yourself. Never accept a rejected result by editing the journal.
7. `blocked`: report the findings to the user and decide with them (retry, do it yourself, or
   change the task).
8. `needs_decision`: see section 6.

Parallel dispatch is for hosts that support it, and only where the write scopes do not overlap.
Because only one hand-off is open at a time, parallel work needs one order per worker run one after
another through `create`; the first version does not support two open orders. Treat parallel
workers as not available until a later step lifts the limit.

## 5. Inline procedure (no subagents: the default fallback)

The same order runs in the main agent, inside a delimited block. This is a first-class mode, not a
degraded one: the checks are identical. What is lost is the fresh context, so the independent view
is weaker; say so in the summary of the result.

1. `handoff.py create --mode inline ...`.
2. `handoff.py prompt --id H-001` prints the block. Work inside it as if you were another agent:
   read only the order, its inputs and the phase file; write only inside `allowed_write_paths`;
   use `--actor worker:<name>` (or `BOARDMIG_ACTOR`) for every journal call; do not ask the user.
3. At `=== END WORKER BLOCK ===` stop being the worker, write nothing more into the worker's
   scope, and run `handoff.py verify --id H-001`.
4. Continue as in section 4, steps 5 to 8.

A main agent that records a decision or phase event inside the open block is caught by the audit
(it must use the worker actor, which is refused those commands); the honest way is to leave the
block first.

## 6. Questions go up

A worker never asks the user. If it needs an answer it writes `status: needs_decision` with
`open_questions` (a topic, the question, at least two options, optionally why). `verify` closes the
hand-off as `needs_decision` (exit 8) and prints each QUESTION and its OPTIONS. Then the main agent:

1. Asks the user each question (`AskUserQuestion`, one at a time, using the worker's options).
2. Records each answer VERBATIM: `journal.py decision --topic <topic> --question ... --answer ...`.
3. Re-dispatches: `handoff.py create ... --supersedes H-001`. The script refuses it until every
   question of H-001 has a decision recorded AFTER the hand-off closed (an older decision on the
   same topic does not count), and copies the answers into `context_decisions` of the new order.

## 7. The files

`work_order.json` (schema: `references/work_order.schema.json`), `result.json` (schema:
`references/handoff_result.schema.json`) and `prompt.md` live in `output/handoffs/H-NNN/`. The
snapshot lives in `output/.boardmig/handoffs/H-NNN.snapshot.json` and is never edited. Both
schemas can be checked by hand: `python scripts/validate_artifact.py work_order <file>` and
`python scripts/validate_artifact.py handoff_result <file> --work-order <order>`.

## 8. Host notes

Every host-specific statement below is UNVERIFIED and must be confirmed on the host before the
first real use ("to be verified on the host"). The contract does not depend on any of them: if a
host cannot start a subagent, use the inline procedure.

| Host | How a subagent would be started | Status |
|------|--------------------------------|--------|
| Claude Code | The Task / subagent tool, passing the text of `handoff.py prompt`; the subagent needs file read, file write and shell access, and the `chipdocs` MCP server if the order needs NXP facts | to be verified on the host (does a subagent inherit the MCP servers? is the shell tool available to it?) |
| GitHub Copilot (agent mode) | A custom agent or sub-agent in the workspace with the same tools; the order and result are files on disk, so no chat state is needed | to be verified on the host (agent availability, tool set, MCP access) |
| Any other host | No subagents with MCP access: always the inline procedure | to be verified on the host (a later version may add subagents) |

What a host must provide for the subagent mode: the ability to start an agent with a fresh context
and a prompt, read access to the skill and the output folder, write access limited by convention to
the order's scope (the script enforces it afterwards, not before), and a way to wait for it.

## 9. Failure table

| Situation | What to do |
|-----------|------------|
| `create` refuses: "hand-off H-00N is still open" | `verify` it, or `abandon` it with a reason |
| `create` refuses: "phase P is not in progress" | `journal.py emit --type phase.start --phase P` first (after `gate-check`) |
| `create` refuses: "expected output ... is a protected path" | Choose another output path; protected files never change through a worker |
| `verify`: "work_order.json is missing or was changed" | The order was edited after `create`. Do not accept; `abandon` and create a new one |
| `verify`: "outside allowed_write_paths" or "protected path" | Revert those files (git, or restore from the sources), then create a new hand-off, or do the work yourself; tell the user |
| `verify`: "claimed hash does not match the file" | The worker edited the file after writing the result, or stated a wrong hash: reject; create a new hand-off |
| `verify`: "artifact gate: ..." | The phase artifact is not good enough. Fix it yourself or create a new hand-off |
| `verify`: "main-agent event ... was recorded while the hand-off was open" | A decision or phase event was written during the hand-off. Tell the user; the event stays in the journal (append-only), and the hand-off must be redone |
| `verify`: "fidelity check: ERROR[...]" | The report of the Phase 7.5 verifier does not match the approved plan or the quality gates (section 10). Read the code, fix the cause in the project (Phase 7 loop) or route it through the capability-gap gate, then create a new hand-off, or write the report yourself and run `fidelity_check.py` |
| `verify` exit 3 | `pip install jsonschema`, then run it again |
| `verify` exit 4, or `CHAIN=broken` | STOP and tell the user (rule 17); never repair the journal |
| A phase cannot end: "hand-off H-00N ... is still open" | `verify` or `abandon` it |
| The subagent never finishes | `abandon --reason "worker did not finish"`, and do the work yourself or retry |

## 10. The Phase 7.5 fidelity verifier (first use of the contract, Step 6c)

Why this phase first: it is read-mostly, needs no MCP server, and its output is checkable by a
script. The worker reads the approved plan and the delivered project and writes
`fidelity_report.md`: one row per feature with `id | status | delivered | implementation |
evidence`. The writer of the code is the reviewer least likely to see its stubs, so a worker with
a fresh context (or at least a separate block) is a useful second pair of eyes.

```
python scripts/handoff.py --out ./output create --preset fidelity [--mode inline]
python scripts/handoff.py --out ./output prompt --id H-001        # the work-order text for the worker
python scripts/handoff.py --out ./output verify --id H-001
```

`--preset fidelity` fills in: worker `fidelity_verifier`, phase `7.5` (it must be in progress), the
task text (reconcile every feature, run the three scans, run `fidelity_check.py`, never edit the
project, return `blocked` with one finding per undelivered feature), inputs (`migration_manifest.json`,
`layer_map.json`, `migration_log.md`, the project folder), write scope (`fidelity_report.md`, the three
scan reports, the result file), expected output `fidelity_report.md`, `--artifact-gate` and
`--check fidelity_check`. The project folder is an input but never writable. Anything a
`create` option adds (`--allow`, `--forbid`, `--minutes`, `--decision`) is added to it.

What `verify` adds for this order, on a `done` result (the order carries
`verify_checks: ["fidelity_check"]`):

1. The phase artifact gate (the same table check as `phase.end 7.5`).
2. `fidelity_check.py`: one row per feature in the id column (no duplicates), the status equal
   to the approved manifest, `delivered=yes` with an implementation and evidence for every
   in_scope feature, a source file named in the implementation cell exists in the project, every
   capability_gap feature has a `capability_gaps` entry with a resolution, the plan approval and the
   deviations are valid, and the whole-project stub scan, the warning gate and the registration
   check passed on the CURRENT project tree.
3. The write scope: editing a project file, the manifest or the layer map is a violation even when
   the report is good.

A worker that finds a feature that is not delivered writes the report with `delivered=no`
and returns `blocked` with one error finding per feature; `verify` reports the findings (exit 9)
and the main agent decides with the user: finish the feature in the Phase 7 loop, or the
capability-gap gate, then reconcile again. A worker that claims `done` over a report that says `no`
is rejected by the script, not by reading.

The preset lets the worker write `fidelity_report.draft.md` (the output of `scripts/fidelity_draft.py`,
Step 7) next to the report, and its task text says the draft is a list of leads and not a result. The
draft cannot get a worker through `verify`: a row that still holds `TO CONFIRM` or `?` fails
`fidelity_check.py` with `DRAFT_LEFT`, so a worker that hands in the unreviewed draft as the report is
rejected (`tests/test_fidelity_draft.py`).

The script check also works without any hand-off: `python scripts/fidelity_check.py` after the
main agent writes the report itself. The hand-off adds the fresh view and the scope audit; it does
not add a different rule set. Whoever wrote the report, the verdict of the script is the verdict
of the hand-off (`tests/test_fidelity.py` runs seven report defects both ways and compares them).

Evaluation of the pilot (2026-12-01, fixture-based, no host with real subagents was available):
the measurable result is that the verdicts and the
reports are identical in inline and in a separate-process worker; the value of a real fresh-context
model (does it catch stubs the writer missed?) is NOT measured and needs a real run on a host.
