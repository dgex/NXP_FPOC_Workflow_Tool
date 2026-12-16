# board-migrator - Phase details (index)

The per-phase operating instructions for the board-migrator skill (Phase 0 -> 9). SKILL.md carries
the Phase 0 -> 9 one-line overview and the Commands Summary. When it is time to EXECUTE a phase,
read ONLY that phase's file below plus `critical_rules.md`; the other phase files are not needed.
Rule numbers refer to `references/critical_rules.md`.

| Phase | File | Topic |
|---|---|---|
| 0 | `phases/phase_0.md` | Preflight |
| 1 | `phases/phase_1.md` | Ingest & parse (STRUCTURED ARTIFACTS + full doc-set review) |
| 2 | `phases/phase_2.md` | FEASIBILITY ASSESSMENT (EARLY GATE) -> delegate to `mcu-feasibility-assessor` |
| 3 | `phases/phase_3.md` | LAYER LABELING PASS -> delegate to `layer-labeler` |
| 4 | `phases/phase_4.md` | Migration manifest (PLAN GATE: layer map + plan, confirmed together) |
| 5 | `phases/phase_5.md` | Create a NEW standalone FREESTANDING project at `./output/${DEMO_NAME}/` |
| 6 | `phases/phase_6.md` | Pin/clock config (local generator) -> delegate to `pin-clock-config` |
| 7 | `phases/phase_7.md` | Integrate + build + flash/verify (INCREMENTAL LOOP, LOWER LAYERS ONLY) |
| 7.5 | `phases/phase_7_5.md` | Fidelity reconciliation (HARD GATE before README) |
| 8 | `phases/phase_8.md` | README & report |
| 9 | `phases/phase_9.md` | Publish lessons (skipped when memory is off) |

## Working from disk (every phase)

All state of a run is on disk, so a phase can be started by a brand-new session (or a worker) that
has none of the chat history:

1. `J resume` - checks the chain and prints the position, the decisions, the approvals, the physical
   side effects and what to do next.
2. `J brief --phase N` - prints only what that phase needs: position, the decisions and assumptions
   that apply, approvals and whether they are still valid, the input artifacts with their hashes
   (or `missing`), the milestone state, the open items, and the reference file to read. Output is
   `KEY=VALUE` lines plus a short text; it changes nothing.
3. Read `phases/phase_N.md` and `critical_rules.md`, then work.

With guards version 9, the BOM and netlist files are parsed (`bm.py inputs tables build`), every fact
in `analysis/net_pin_map.json` and `analysis/hardware_inventory.json` carries a `reliability` value
and a citation of the matching kind (page, net or refdes), and `phase.end 1` checks both. Facts that
rest only on a schematic PDF or an unindexed document form `analysis/unverified_facts.md`
(`bm.py inputs unverified`); the plan approval must bind it (`--artifact`), and `phase.end 4` and the
Phase 6 start gate refuse a stale or unbound list. `brief` prints `TABLES=` and `UNVERIFIED_COUNT=`, and
`resume` warns when a parsed table file changed. Journals with an older guards version are not affected.

Also with guards version 9, `bm.py inputs sdk build` indexes the structure of the EVK SDK (paths of
boards, devices with their linker and startup files, drivers and examples; no file text), and the
lookups `inputs sdk board|device|driver|example|search` replace listing the SDK tree. This is
information only: no gate depends on it. `brief` prints `SDK_INDEX=` and `resume` warns when the SDK
folder is gone or its version changed.

With guards version 8, `phase.end 1` needs a script-written `inputs.indexed` event (`journal.py
inputs-indexed`, after `bm.py inputs build`; `--none` when the user gave no documents, which passes
with a warning) and every `{doc, page}` citation of the Phase 1 analysis files must point to a page of
the index (`bm.py inputs check-citations`). `brief` prints `INPUTS_INDEXED=`, and `resume` warns when
the index or an indexed file changed since Phase 1.

With guards version 10, a `config.resolved` event with the outcome `found`, `updated` or `generated`
needs the user's approving answer (`journal.py config-resolved --answer "<verbatim>"`, recorded after
the CONFIG SIGN-OFF stop of Phase 0 Step A), and `phase.end 0` is refused when the config file changed
after that answer. `brief` prints `CONFIG_SIGNOFF=approved|missing`. Older journals are not blocked.

With guards version 13, `phase.end 0` also needs a script-written `install.probe` event (Phase 0 Step A0:
`bm.py probe`, then `journal.py install-probe --outcome ...`; `installed_reload` and `declined` pass with a
warning). `brief` prints `INSTALL_PROBE=`. Older journals are not blocked.

With guards version 7, `phase.end 0` needs a script-written `config.resolved` and `sdk.ready` event
(Phase 0 Steps A and B; `declined` and `no_mcp` outcomes pass with a warning), and `resume` warns when
the migration config changed since Phase 0.

With guards version 6 (CRITICAL RULE 21), `phase.end 4` also runs `structure_check.py plan` (a
`path_map` that does not cover the source tree is a warning there) and `phase.end 7.5` runs
`structure_check.py delivered` (its errors block). Both journal a script-only `structure.check`
event and print a `STRUCTURE_CHECK=` line; `brief` prints the latest one.

With guards version 5, every `phase.end` / `phase.skip` also writes `.boardmig/checkpoint.txt` (the
brief for the NEXT phase) and journals a script-only `phase.checkpoint` event with its hash and the
hashes of the next phase's inputs. Decisions go to `J decision`, announced defaults to `J assumption`;
anything the next session must know and that is not in the journal or in an artifact is lost.

In phases 1, 2, 3, 6, 7 and 7.5 the main agent may give a bounded piece of work to a worker
(`scripts/handoff.py`, rule 20, `references/handoff.md`); the worker starts from the same disk state
(`J --actor worker:<name> brief --phase N`) and the main agent still owns every question, decision,
approval and phase event.

## Journal and memory hooks (every phase)

Each phase is bracketed by the session journal (rule 17) and, only when memory is turned on (off by default), consults
shared memory at fixed points (rule 18). The exact commands, options, and failure handling are in
`references/journal_and_memory.md`; this table says WHEN. `J` = `scripts/journal.py`,
`M` = `scripts/memory.py`.

| Phase | Before | During / at the end |
|---|---|---|
| 0 | If `./output/.boardmig/journal.jsonl` exists: `J resume`, read the context pack, ask the user how to continue. Else finish preflight (the install probe, `bm.py probe`; `bm.py config find`; a missing config is drafted and written; then the CONFIG SIGN-OFF stop: the config is shown and the agent waits for the user's approving answer, a found file too; the EVK SDK is registered through the MCUXpresso MCP, see `phases/phase_0.md`), then `J init ...` (`--memory on` only when `MEMORY_ENABLED=1`) | `J install-probe --outcome ...` (guards 13), `J config-resolved --outcome ... --answer "<the user's sign-off>"` (guards 10), `J sdk-ready --outcome ...`, `J emit phase.start/phase.end --phase 0` (guards 7: `phase.end 0` needs `config.resolved` and `sdk.ready`; guards 13 also `install.probe`); when memory is on, `M sync` (clone or refresh the knowledge repo; failure is soft) then `M begin` (create the run branch + worktree; failure is soft) |
| 1 | `J gate-check --phase 1`; `M search` (SoC / peripherals / source family); `bm.py inputs build` for the document sets, then `inputs outline|search|page`; `bm.py inputs tables build` for BOM and netlist files (guards 9); `bm.py inputs sdk build` for the EVK SDK structure (guards 9, no gate) | `J inputs-indexed` (guards 8) after the index is finished; `J decision` for each user answer; `J emit artifact.write` for `analysis/` outputs; `J assumption` for each announced default; `phase.end` (blocked until `analysis/source_summary.md`, a valid `analysis/net_pin_map.json`, and, with guards 5, a valid `analysis/feature_inventory.json` and `analysis/hardware_inventory.json` exist; with guards 8 also an `inputs.indexed` event and valid document citations; with guards 9 also a `reliability` value and a matching citation on every fact) |
| 2 | `J gate-check --phase 2`; `M search` (target limits, errata) | `artifact.write feasibility.md` (it must contain a `Verdict:` line, see Phase 2); INFEASIBLE answers recorded with `J decision`; reflect: `M propose` what the analysis taught you or `M skip --reason`; `phase.end` (blocked until a verdict line and a reflection exist) |
| 3 | `J gate-check --phase 3` | `artifact.write layer_map.json`; `phase.end` (blocked until the map passes the schema and the file-coverage check) |
| 4 | `J gate-check --phase 4`; `M search` (mappings, guidance only) | `python scripts/guidelines.py resolve [--config CFG]` (writes `effective_guidelines.md`, journals the hash); `python scripts/structure_check.py plan` (writes `structure_map.md`); present layer map + plan + structure map + guideline files + the recorded decisions; on confirmation `J approve --gate plan` (binds `layer_map.json` + `migration_manifest.json` + `effective_guidelines.md`, and with guards 9 and a non-empty list `analysis/unverified_facts.md`), then `phase.end` (blocked until `migration_plan.md` exists and both JSON files validate) |
| 5 | `J gate-check --phase 5` (fails without a VALID plan approval); `bm.py inputs sdk example --board <id> --find "<words>"` to find the closest example (guards 9) | `artifact.write` for the baseline project notes; `phase.end` |
| 6 | `J gate-check --phase 6`; `M search` (pin / clock ordering) | `artifact.write pin_info.json`; reflect (`M propose` or `M skip --reason`); `phase.end` (blocked until `pin_info.json` validates, `pin_mux.c/.h` and `clock_config.c/.h` are in the project, and, when the manifest has structured clock targets, `clock_check.py` passes on the project's `clock_config.c`) |
| 7 | `J gate-check --phase 7` | First: ask the user to connect the board and the probe and record the answer (`J decision --topic hardware_connected` or `hardware_skip`), then `python scripts/carry_in.py copy --all` (whole-file copy of every `preserve` file). Per milestone: `J milestone start`; build via `bm.py build` (journals itself); look for the probe again, then `J emit flash.done/flash.skipped`; then, in this order, `stub_scan.py --files <milestone files>`, `warning_gate.py`, `check_registration.py` (each journals a script-only result; a blocking finding stops the sign-off); present the deviations and record each approval with its hash (`deviations.py list`, `J decision --topic deviation:<id>`); sign-off via `J approve --gate milestone:<name>`; reflect: `M propose --milestone <name>` for every fixed, generalizable defect or `M skip --reason` (required before `J milestone complete`). Any edit after the build means build and the three checks again. Then the last milestone `end_to_end` (the user's own test: `J milestone start --name end_to_end`, `end_to_end_test.md`, sign-off `J approve --gate milestone:end_to_end` or the decision `end_to_end_skip`); `phase.end` only when every milestone is complete, `end_to_end` is signed off or skipped, AND `carry_in.py verify` is clean |
| 7.5 | `J gate-check --phase 7.5` (also re-checks the carried files) | `stub_scan.py --phase 7.5` (whole project), `warning_gate.py`, `check_registration.py`, `structure_check.py delivered` (guards 6); `artifact.write fidelity_report.md` (one table row per manifest feature id); reflect (`M propose` or `M skip --reason`); `phase.end` (blocked until every feature id has a row, the three results pass on the current project, and every deviation is approved) |
| 8 | `J gate-check --phase 8` | `J verify`; `phase.end` |
| 9 | `J gate-check --phase 9` | `M publish` (validate, push the run branch, print the PR link); `phase.end`. Memory off: `J emit phase.skip --phase 9 --kv reason=...` |

A failing `gate-check` is a STOP: tell the user what is missing; never work around it.
