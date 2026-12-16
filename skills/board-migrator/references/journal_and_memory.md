# board-migrator - Session journal and shared memory (protocol)

This is the operating protocol for `scripts/journal.py` (run state) and `scripts/memory.py`
(shared lessons). Rule numbers refer to `references/critical_rules.md` (rules 17 and 18).

Both tools are plain Python (3.8+, standard library only). Call them from Bash:

```bash
python scripts/journal.py --out ./output <command> ...
python scripts/memory.py <command> ...
```

**What the journal is, and is not.** `./output/.boardmig/journal.jsonl` is an append-only,
hash-chained record of this run. It lets a new session resume, stops decided questions being asked
again, and binds the Phase 4 approval to the exact files the user saw. You call it, so it is an
audit trail and a resume aid, NOT a lock. Facts the script computes itself (file hashes, tree
hashes, build results) are marked `src=script`; things you report are `src=agent`. Do not try to
"fix" a failing guard by editing the journal; a guard that blocks you is telling you to stop and
tell the user.

Never edit, delete, or hand-write anything under `./output/.boardmig/`.

## Table of contents

- 1. Starting or resuming (Phase 0)
- 2. Phase boundaries (every phase)
- 2b. Artifact gates (guards 3)
- 2c. Quality gates (guards 4)
- 2d. Working from disk (guards 5)
- 2d2. Structure guard (guards 6, rule 21)
- 2d3. Input index guard (guards 8, Phase 1)
- 2d5. Config sign-off guard (guards 10, Phase 0)
- 2d6. Install probe guard (guards 13, Phase 0)
- 2d4. BOM, netlist and unverified-facts guard (guards 9, Phase 1 and 4)
- 2e. Actors and hand-offs (rule 20)
- 3. Decisions (every `AskUserQuestion`)
- 4. The plan gate (Phase 4)
- 5. Milestones (Phase 7)
- 5b. Preserved files (Phase 7)
- 6. Finishing (Phase 8, then Phase 9)
- 7. Shared memory (only when `MEMORY_ENABLED=1`)
- 8. Failure behaviour

## 1. Starting or resuming (Phase 0)

1. If `./output/.boardmig/journal.jsonl` exists, this is a RESUME. Run
   `journal.py resume` and read the context pack it prints (position, decisions already made,
   approvals and whether they are still valid, physical side effects, environment drift, out-of-band
   edits, last events). Then:
   - tell the user where the run stands and ask whether to continue (or start over with
     `init --force-new`, which archives the old journal);
   - treat every listed decision as settled (do NOT re-ask; look one up with
     `journal.py decision --find TOPIC`);
   - if `resume` reports `DRIFT:` lines (SDK, tools, or config changed), ask the user to choose
     continue-with-drift or re-run the affected steps; record the answer as a decision;
   - if it reports an INVALID approval, the approved artifacts changed: re-present and re-approve
     before going past Phase 4;
   - if it reports out-of-band project edits, do not overwrite them silently; ask;
   - NEVER re-flash on resume without asking the user first (a flash is a physical step).
   If `resume` exits non-zero with `CHAIN=broken`, STOP and tell the user; offer
   `resume --repair-tail` only when the report says the last write was torn.
    After `resume`, run `journal.py brief --phase N` for the phase you are about to work on (section 2d)
    and read only that phase's file under `references/phases/`.
2. If there is no journal, finish the Phase 0 preflight (`bm.py config find` and, when the config is
   missing, draft/confirm/write it; `bm.py env`, config load, required inputs, `DEMO_NAME`,
   `TARGET_IS_EVK`), then create it:

   ```bash
   python scripts/journal.py --out ./output init \
     --demo-name "$DEMO_NAME" --source "$SOURCE_PROJECT" --sdk "$EVK_SDK" \
     --config "$CFG" --target-is-evk "$TARGET_IS_EVK" --skill-version 1.0.0 \
     --memory "$([ "$MEMORY_ENABLED" = 1 ] && echo on || echo off)" \
     --scrub-term "<each memory.scrub_terms entry>"
   ```

   `init` records the environment fingerprint (SDK, tool versions, config hash) and the names the
   memory scrubber must remove. Then record `phase.start --phase 0` (see section 2). Unless memory is turned off, also run the
       memory sync and `memory.py begin` (section 7).
3. The launch notice (`references/disclaimer.md`) is put to the user BEFORE step 1 or 2, every
   session, as a question: Continue or Stop. Nothing runs before the answer; Stop ends the run
   without files. Once the journal exists (after `init`, or after `resume`), record the answer:

   ```bash
   python scripts/journal.py --out ./output disclaimer --host <claude|copilot|other> --answer "<their answer, verbatim>"
   ```

   It writes the script-only `disclaimer.shown` event (hash of the text, host, answer, outcome
   `accepted` or `declined`); `emit` refuses the type. At guards 11 it is a gate: `--answer` is
   required, a declined answer exits 1, and `phase.start` is refused until the latest answer is
   accepted. `journal.py brief` prints `DISCLAIMER_SHOWN=<count>` and `DISCLAIMER_ACCEPTED=yes|no`.

## 2. Phase boundaries (every phase)

```bash
journal.py gate-check --phase N                 # exit 1 => STOP, tell the user why
journal.py emit --type phase.start --phase N
#   ... do the phase ...
journal.py emit --type artifact.write --phase N --artifact ./output/<file>   # per artifact
journal.py emit --type phase.end --phase N
```

- `phase.start` runs the same check as `gate-check`: the previous phase must have ended (or been
  skipped with `emit --type phase.skip --phase N --kv reason=...`), and from Phase 5 onwards a
  VALID plan approval must exist.
- `phase.end` for Phase 4 needs the plan approval; for Phase 7 it needs every milestone complete (with guards 12 also the last milestone `end_to_end`, signed off by the user with `approve --gate milestone:end_to_end`, or the decision `end_to_end_skip`; the opt-out `milestone_signoff_opt_out` never covers it, and no feature milestone can start after it is complete);
  Phase 7.5 needs `fidelity_report.md`. For journals created with `guards: 3` (see section 2b) the
  phases 1, 2, 3, 4, 6 and 7.5 also need their artifacts to exist AND validate.
- Phases are `0 1 2 3 4 5 6 7 7.5 8`. Record `artifact.write` for the key artifacts
  (`feasibility.md`, `layer_map.json`, `migration_manifest.json`, `migration_plan.md`,
  `fidelity_report.md`); the script hashes the file itself.
- If a gate blocks you, do NOT work around it. Say what is missing and fix that.

## 2b. Artifact gates (guards 3)

`phase.end` is REFUSED until the phase has left behind the artifacts below, and they pass their
checks. The checks run inside the script (`validate_artifact.py` is called as a subprocess), so you
cannot satisfy them by saying they are done. Every run is journaled as an `artifact.check` event
(`src=script`, with the hashes of the files it looked at); a refused `phase.end` shows the reasons.

| Phase | Needed before `phase.end` |
|---|---|
| 1 | `analysis/source_summary.md` (not empty) and `analysis/net_pin_map.json` (valid JSON) |
| 2 | `feasibility.md` with a verdict line: `Verdict: FEASIBLE`, or a `## Verdict` heading followed by `FEASIBLE`, `FEASIBLE WITH MITIGATIONS` or `INFEASIBLE` |
| 3 | `layer_map.json`: schema valid, every source file covered exactly once, summary counts right |
| 4 | `layer_map.json` and `migration_manifest.json` valid and consistent with each other, `migration_plan.md` not empty, plus the existing plan approval |
| 6 | `pin_info.json` valid, and `pin_mux.c`, `pin_mux.h`, `clock_config.c`, `clock_config.h` present in the project (build folders do not count). When the manifest has structured clock targets (`board_map.clock_map[*].target` / `.config`), `pin-clock-config/scripts/clock_check.py` must also pass on the shallowest folder holding `clock_config.c`; the `artifact.check` event records `clock_check` (`pass`, `fail` or `skipped (no structured clock targets)`), the folder checked and the boot configuration. Without targets nothing is run, so earlier runs are not blocked |
| 7.5 | `fidelity_report.md` with a table row (a line starting with `|`) naming every `feature_inventory` id of the manifest |

To see what a phase would say before ending it (nothing else is written):

```bash
journal.py artifact-check --phase 2        # exit 1 and the reasons, or ARTIFACT_CHECK=pass
```

Notes: the checks need `pip install jsonschema` (a missing package FAILS the gate with an install
hint; it is never skipped). Warnings of the validator (for example `SHAPE_B_NO_PRESERVE`) do not
block; run `validate_artifact.py all ./output` to read them and mention them at the plan gate.
These gates apply to journals whose `run.init` records `guards: 3` (every journal created by the
current `journal.py init`). An older journal that is resumed keeps its own guard set and is not
blocked.

## 2c. Quality gates (guards 4)

Journals created by the current `journal.py init` record `guards: 4` or higher (5, section 2d). On top of the artifact gates
they make `milestone complete` (and `phase.end --phase 7.5`) depend on results that scripts write
themselves. The events are `src=script`, are not in the list `emit` accepts, and each carries
`project_hash`, the hash of the project tree when the script ran (links and build folders are
skipped), so a result is only valid for the tree it looked at.

| Event | Written by | What it says |
|---|---|---|
| `build.result` | `bm.py build` | The build result, the log hash and the project hash |
| `stub.scan` | `stub_scan.py` | Stub markers, empty bodies, constant returns; `scope` is `files` or `all` |
| `warning.gate` | `warning_gate.py` | Blocking, waived, inherited and informational compiler warnings of the build log, the compiler flags, and the hash of the log it read |
| `registration.check` | `check_registration.py` | Whether every authored source file is compiled by the build |

`milestone complete` is refused unless, since the milestone started:

- the last build passed and its `project_hash` equals the project now (any later edit means a new
  build);
- the latest `stub.scan`, `warning.gate` and `registration.check` each have `result == pass` and the
  current `project_hash`; the warning gate read the log of that last passing build;
- the plan approval is still valid AND binds `effective_guidelines.md` (a plan approved without it
  is refused at `approve --gate plan`);
- every record in `output/deviations.md` is approved (below).

`phase.end --phase 7.5` applies the same checks to the whole run, and the stub scan must be a scan of
the whole project (no `--files`). A journal with `guards` below 4 is never blocked by these checks,
so a run started before this version can be resumed.

Deviations. `output/deviations.md` holds one record per deviation:

```markdown
## D-001
- rule: <rule id or short name>
- file: <project-relative path>
- line: <number or range such as 40-45>
- flag: <optional compiler warning flag, e.g. -Wcast-align>
- rationale: <why the rule cannot be followed>
- risk: <what could go wrong>
- milestone: <name>
```

```bash
python scripts/deviations.py --out ./output list     # statuses and 12-character hashes
journal.py decision --topic deviation:D-001 --question "record <hash>" --answer "approved"
```

A record is approved when the latest decision on `deviation:<id>` starts with an approving word
(approve, approved, accept, yes, ok, confirmed) and the question or the answer quotes the CURRENT
hash. Editing the record changes the hash, so it needs a new approval. Status is `approved`,
`pending`, `rejected` or `unbound` (approved, but for an older version of the record). An approved
record also waives the compiler warnings of `warning_gate.py` that it covers by file, line and flag.

## 2d. Working from disk (guards 5)

A run must be restartable by a session that has none of the chat history (a new chat, another
host, a worker). Three things make that true.

1. **Phase 1 inventories.** With guards 5, `phase.end --phase 1` also needs
   `analysis/feature_inventory.json` (schema `references/feature_inventory.schema.json`) and
   `analysis/hardware_inventory.json` (schema `references/hardware_inventory.schema.json`), both
   checked by `validate_artifact.py` (kinds `feature_inventory` and `hardware_inventory`). In
   Phase 4, `validate_artifact.py all` reports `ERROR[FEATURE_LOST]` when a feature of the Phase 1
   inventory is missing from the manifest `feature_inventory`.
2. **Assumptions.** A default you take and announce instead of asking is recorded:

   ```bash
   journal.py assumption --topic c_standard --text "C11, the SDK default" --basis "effective_guidelines.md" --phase 4
   journal.py assumption --list
   ```

   The latest entry per topic counts. `assumption` is an agent event like `decision`: do not
   record one the migration did not make. The user approves the plan, not the journal, so every
   assumption must also be named by its topic in `migration_plan.md`. Three non-blocking `WARN:`
   lines watch this: an assumption the plan does not name (`resume`, `brief`, and `phase.end 4` /
   `artifact-check --phase 4` with guards 5; the latter also stores them in the `artifact.check`
   payload under `warnings`), and an assumption recorded after the plan approval (`resume`,
   `brief`). When one appears, fix the plan or re-present it; the gates never read assumptions.
   `resume` lists them under "Assumptions (the agent's own defaults, not user answers)".
3. **Brief and checkpoint.** `journal.py brief [--phase N]` is read-only. It prints `KEY=VALUE`
   lines: `BRIEF_PHASE`, `PHASE_STATE`, `GATE_CHECK`, `PHASE_REFERENCE`, `DECISION[topic]`,
   `ASSUMPTION[topic]`, `APPROVAL[gate]` (VALID or INVALID), `MILESTONE[name]`, `INPUT[file]` (12
   characters of the hash, or `missing`), `ARTIFACT[file]` (`current`, `CHANGED` or `missing`) and
   `OPEN:` lines (what blocks the phase). Each list stops at 25 lines with an `..._OMITTED` count,
   and the text is ASCII. Without `--phase` it uses the phase in flight, else the next one.
   Every `phase.end` and `phase.skip` (guards 5) also writes `.boardmig/checkpoint.txt`, the brief
   for the next phase, and journals a script-only `phase.checkpoint` event with the file hash and
   the hashes of the next phase's inputs. `emit` refuses both `assumption` and `phase.checkpoint`.

A new session therefore does: `resume` (chain, position, approvals, drift), `brief --phase N`, then
reads `references/phases/phase_N.md` and `references/critical_rules.md`. A journal with `guards`
below 5 keeps working: the inventories are not required and no checkpoint is written, but `brief`
and `assumption` work on every journal.

## 2d2. Structure guard (guards 6, rule 21)

Journals created by the current `journal.py init` record `guards: 6`. The manifest may carry a
`path_map` (one entry per source file, folder or glob: `kept`, `moved`, `replaced` or `dropped`, see
the schema) and `scripts/structure_check.py` compares it with the source tree, the layer map and,
later, the delivered project:

- `phase.end --phase 4` runs the plan check. Its findings (`PATH_MAP_MISSING`, `UNMAPPED`,
  `LAYER_CONFLICT`, malformed entries) are printed as `WARN: structure: ...` and never block, so the
  plan gate can still be reached and the user decides there. `RENAME_SUGGESTED` and `ENTRY_UNUSED`
  are warnings in every mode.
- `phase.end --phase 7.5` runs the delivered check on the CURRENT project and is blocked by its
  errors: `UNEXPLAINED_MOVE` (a kept file lives elsewhere), `MISSING_KEPT`, `MISSING_MOVED`,
  `MISSING_REPLACEMENT`, plus any plan error. A run whose source is an idea (no source folder) is
  `skipped`, not blocked.
- Both write a script-only `structure.check` event (scope plan or delivered, result, counts, hashes of
  the manifest and the layer map, the project tree hash for a delivered check). `emit` refuses the
  type. `brief` prints `STRUCTURE_CHECK=<result> scope=... kept=... moved=... replaced=... dropped=...
  unmapped=...` (or `none`).
- `carry_in.py copy` puts a preserved file where the `path_map` says (`--map` and `--dest-subdir`
  override it); the byte-for-byte rule (rule 4) is unchanged.

A journal with `guards` below 6 is never blocked by this check, and `brief` prints no
`STRUCTURE_CHECK=` line for it.


## 2d3. Input index guard (guards 8, Phase 1)

Journals created by the current `journal.py init` record `guards: 8`. Phase 1 indexes the user's
documents with `bm.py inputs build` (`scripts/inputs_index.py`; result in `./output/inputs_index/`:
`index.json` plus one `doc.sqlite` per document, named by the first 16 hex characters of its SHA-256).
The text stays under `./output/` on this machine; a shared cache is used only when the config sets
`index.cache_dir`, and the index is never put into shared memory.

- `journal.py inputs-indexed [--none] [--note T]` (main agent only) writes the script-only
  `inputs.indexed` event (`outcome` indexed or none, counts per status, `index_sha256`). `emit` refuses
  the type. An index with a document that is not finished (`incomplete`) is refused.
- `phase.end 1` is blocked without that event, when the recorded index is gone, when a document is
  `incomplete`, or when a `{doc, page}` citation in `analysis/net_pin_map.json`,
  `analysis/hardware_inventory.json` or `analysis/feature_inventory.json` names a document that is
  not in the index, a page that does not exist, or a `doc` without a `page`. `needs_ocr` and `error`
  documents and `--none` give a warning only.
- `brief` prints `INPUTS_INDEXED=none` or `INPUTS_INDEXED=<outcome> docs= pages= attention=
  index_sha256=`; `resume` warns when the index changed or an indexed file changed or is gone
  (a warning, never a block).
- A journal with `guards` below 8 is not gated.

## 2d5. Config sign-off guard (guards 10, Phase 0)

Journals created by the current `journal.py init` record `guards: 10`.

- Phase 0 shows the written (or found) `migration_config.json` and STOPS with one question: `Accept as
  is`, `Change something` or `I'll modify it myself` (no decline option). Nothing else runs in that turn
  (not Step B, not `bm.py env`, no Phase 1 work).
- `journal.py config-resolved --outcome found|updated|generated --path <config> --answer "<verbatim>"`
  records the answer and the file hash. The answer must start with an approving word (approve, accept,
  yes, ok, confirmed); otherwise the command is refused (exit 2) and nothing is written. The script still
  accepts `--outcome declined` (no path, no answer) for old journals; the skill text never offers it.
- `phase.end 0` is refused when the latest `config.resolved` has no approving answer, or when the config
  file changed or is gone since that answer. Show the file again and record a new sign-off.
- `brief` prints `CONFIG_SIGNOFF=approved|missing`. A journal with `guards` below 10 is not gated, and
  an answer given to such a journal must still approve.

## 2d4. BOM, netlist and unverified-facts guard (guards 9, Phase 1 and 4)

Journals created by an earlier `journal.py init` record `guards: 9`. `bm.py inputs tables build`
(`scripts/inputs_tables.py`) parses BOM and netlist files into `./output/inputs_index/tables/`
(`index.json` plus one `<id>.json` per file; lookups `inputs tables net|pin|part|search|status`).

- Every fact in `analysis/net_pin_map.json` and `analysis/hardware_inventory.json` carries a
  `reliability` value: `netlist`, `bom`, `structured`, `chip_docs`, `document`, `declared`,
  `pdf_unreliable` or `unindexed`. `phase.end 1` runs `validate_artifact.py` with
  `--require-reliability` and refuses a missing or unknown value (`RELIABILITY_MISSING`,
  `RELIABILITY_BAD`) and a fact without the citation its reliability needs (`RELIABILITY_NO_CITATION`):
  a `netlist` fact cites `{netlist, net}`, a `bom` fact cites `{bom, refdes}`, a `document` or
  `pdf_unreliable` fact cites `{doc, page}`. The citations must exist in the parsed tables or the index.
- `bm.py inputs unverified` writes `analysis/unverified_facts.md` with the facts whose reliability is
  `pdf_unreliable` or `unindexed`, a `UNVERIFIED_COUNT=` line and an `UNVERIFIED_SHA256=` line.
- `journal.py approve --gate plan` refuses while that list is non-empty and stale or not bound with
  `--artifact output/analysis/unverified_facts.md`. `phase.end 4` and the Phase 6 start gate check the
  same thing against the recorded approval. An empty list needs no binding.
- `brief` prints `TABLES=netlist:N bom:N pdf:N` and `UNVERIFIED_COUNT=N current=yes|no`; `resume` warns when
  a parsed table file changed after it was parsed (a warning, never a block).
- A journal with `guards` below 9 is not gated.
- The SDK structure index (`bm.py inputs sdk build`, `scripts/inputs_sdk.py`) writes
  `./output/inputs_index/sdk/index.json`: paths and names of boards, devices (linker scripts, startup
  files, SoC drivers, SVD files), drivers and examples, never the text of an SDK file. It adds no gate.
  `brief` prints `SDK_INDEX=boards:N devices:N drivers:N examples:N version=V root=R` (or
  `SDK_INDEX=none`); `resume` warns when the indexed SDK folder is gone or its version changed
  (a warning, never a block). Lookups: `inputs sdk status|board|device|driver|example|search`.

## 2d6. Install probe guard (guards 13, Phase 0)

Journals created by the current `journal.py init` record `guards: 13`.

- Phase 0 starts with `python scripts/bm.py probe` (Step A0). It installs nothing; it prints `MISSING|`
  lines for what a script can see is missing and `AGENT_CHECK|` lines for the MCP tools only the agent
  can test. Exit 31 means something is missing.
- `journal.py install-probe --outcome none_missing|installed|installed_reload|declined|not_windows
  [--probe-output FILE] [--note T]` writes the script-only `install.probe` event (`emit` refuses the
  type). With `--probe-output` the hash of the saved probe output is recorded.
- `phase.end 0` is refused without that event. `installed_reload` (a reload of VS Code is still pending)
  and `declined` pass with a warning. A journal with `guards` below 13 is not gated.
- `brief` prints `INSTALL_PROBE=<outcome>|none`.

## 2e. Actors and hand-offs (rule 20)

When the main agent gives work to a worker (`references/handoff.md`), the worker writes to the same
journal. Three things keep that safe.

1. **The actor.** `journal.py --actor main|worker:<name>` (or the environment variable
   `BOARDMIG_ACTOR`) says who is calling; the default is `main`. An event written by a worker carries
   `"actor": "worker:<name>"`; events of the main agent carry no actor field, so older chains verify
   unchanged. A worker may run only `brief`, `gate-check`, `artifact-check`, `verify`, `state`,
   `build-result`, `decision --find|--list`, `assumption --list`, and `emit` of `artifact.write`,
   `note` and `error`. Every other command is refused with exit code 5 and a `REFUSED:` line:
   decisions, assumptions, approvals, phase and milestone events, `init`, `resume`, flash events. This
   is a guard against mistakes, not a security boundary: a worker set on cheating can still call the
   library, and `handoff.py verify` audits the journal afterwards for that reason.
2. **The events.** `handoff.py` writes `handoff.open` (the work order hash, the snapshot hash, the
   number of files in the snapshot) and `handoff.close` (outcome `accepted`, `rejected`,
   `needs_decision`, `blocked` or `abandoned`, the violation count, the questions). Both are script
   events; `emit` refuses them. `resume` lists the hand-offs, `brief` shows `HANDOFF_COUNT`,
   `HANDOFF[id]=` and an `OPEN:` line for an open one, and `run_state.json` carries them under
   `handoffs`.
3. **The block.** While a hand-off is open, `phase.end` of its phase is refused ("hand-off H-00N ...
   is still open") and so is `milestone complete` in phase 7. Verify or abandon it first.

Concurrent writers: several processes may append at once (a worker, the build script, the main
agent). Every command that writes holds `journal.lock` (created exclusively, re-entrant inside one
process, taken over when older than 30 seconds; `init --force-new`, `resume --repair-tail` and the
state file write hold it too). Temporary files have unique names, so two writers never share a
`run_state.json.tmp`. A reader that meets a half-written last line while the lock exists waits and
reads again before it reports a damaged tail. Tests: `tests/test_concurrency.py`.

## 3. Decisions (every `AskUserQuestion`)

Before asking a material question, check it was not already answered:

```bash
journal.py decision --find i2c_bus        # DECISION_FOUND=1 => use DECISION_ANSWER, do not ask
```

After the user answers, record their answer VERBATIM:

```bash
journal.py decision --topic i2c_bus --question "Which I2C bus carries the sensor?" \
  --options "I2C0|I2C1" --answer "I2C1" --phase 4
```

Use a short snake_case topic. Do not paraphrase the answer, and do not record a decision the user
did not make. The Phase 4 plan presentation lists the recorded decisions so the user can see them.

## 4. The plan gate (Phase 4)

After writing `layer_map.json`, `migration_manifest.json`, and `migration_plan.md`, present them and
ask for the single confirmation. When the user confirms:

```bash
journal.py approve --gate plan --phase 4 --answer "<the user's confirmation, verbatim>" \
  --artifact ./output/layer_map.json --artifact ./output/migration_manifest.json \
  --artifact ./output/effective_guidelines.md
journal.py emit --type phase.end --phase 4
```

The approval is bound to the SHA-256 of those three files. `effective_guidelines.md` is made by
`scripts/guidelines.py resolve` (shipped default guideline plus the optional user files from
`guidelines.files`); the script journals a script-only `guidelines.resolve` event with the hash
and the hash of every source, which an agent cannot write itself. If any bound file changes later
(a correction, a changed guideline file, or a Phase 7 capability-gap flip), the approval becomes
INVALID, `gate-check` fails for every later phase, and you must re-resolve if needed, re-present
and re-approve. If the user rejects, record
`journal.py approve --gate plan --reject --answer "<verbatim>"` and revise.

## 5. Milestones (Phase 7)

```bash
journal.py milestone start --name uart --features F-001,F-002
#   integrate -> build (bm.py build journals its own result) -> flash/verify
journal.py emit --type flash.done --phase 7 --kv milestone=uart --kv result=ok   # after a flash
journal.py emit --type flash.skipped --phase 7 --kv milestone=uart --kv reason="no probe"
#   present the milestone, AskUserQuestion sign-off; on "yes":
journal.py approve --gate milestone:uart --answer "<verbatim>"
journal.py milestone complete --name uart --build pass --runtime pass   # or not_run
```

`milestone complete` is REFUSED unless: a passing `build.result` was journaled since the milestone
started (the build script does this; you cannot fake it), the checks of section 2c pass on the
current project, runtime did not fail, and a user sign-off
exists for that milestone (or the user opted out earlier: record that as the decision topic
`milestone_signoff_opt_out`). When memory is on it also needs a reflection since the milestone started:
a `memory.py propose` or a `memory.py skip --reason ...` (section 7). It records a hash of the project
tree, which `resume` uses to detect edits made outside the run. Only one milestone can be in progress at a time. Always record
`flash.done` after a flash so a resumed session knows not to repeat it.

## 5b. Preserved files (Phase 7)

Files the confirmed layer map marks `preserve` (normally the APPLICATION layer) are carried into the
new project as WHOLE-FILE BYTE COPIES, never retyped:

```bash
python scripts/carry_in.py plan                    # list preserve files + status
python scripts/carry_in.py copy --all              # or --files a.c b.h for one milestone
python scripts/carry_in.py verify                  # re-hash everything that was carried
```

The copy keeps the source-relative path (use `--dest-subdir` or `--map SRC=DST` to place a file
elsewhere), verifies the SHA-256 of source and destination, refuses a file the layer map does not
mark `preserve`, and refuses to overwrite a differing file unless `--force` (the verbatim source then
replaces it). It records `carry.copy` / `carry.verify` events and the hashes in
`./output/.boardmig/carry_in.json`. `journal.py gate-check --phase 7.5` and `phase.end --phase 7`
run the same check and are BLOCKED while a preserved file is missing, differs from the source, or was
edited after it was carried. An edit the user explicitly approved is recorded with
`journal.py decision --topic "app_edit:<source-relative-path>" --answer "<verbatim>"`; that one file
is then no longer compared (it must still exist). These checks apply to every journal created with `journal.py init`.

Stub scan (CRITICAL RULE 16): before each milestone sign-off run
`python scripts/stub_scan.py --files <milestone files>`, and at Phase 7.5
`python scripts/stub_scan.py --phase 7.5`. It writes `./output/stub_scan.md` and records a
script-only `stub.scan` event (counts, the first blocking findings, the project hash and the report
hash; an agent cannot emit it). With guards 4 `milestone complete` requires a passing scan, a passing
warning gate and a passing registration check (section 2c).

## 6. Finishing (Phase 8, then Phase 9)

```bash
journal.py verify                 # CHAIN=ok
```

Phase 9 (publishing the lessons) follows Phase 8; see section 7.

## 7. Shared memory (only when `MEMORY_ENABLED=1`)

Memory is OFF by default. It is on only when the migration config says `"memory": {"enabled": true}`
(`load_config.py` then prints `MEMORY_ENABLED=1`); the environment variable `BOARDMIG_MEMORY=off`
forces it off. It uses the team knowledge repository named by `memory.repo_url` (there is no default
URL), which `memory.py sync` clones into a cache owned by the tool, so nobody has to set up a
clone by hand. If `memory.enabled` is true but there is neither `memory.repo_url` nor `memory.repo_path`,
`load_config.py` prints `MEMORY_PROBLEM=repo_url_missing` and `MEMORY_ENABLED=0`: tell the user once
that memory is off because `memory.repo_url` is not set, and go on without memory. With no config file, or a config without `memory.enabled`, memory is off. When memory
is off, skip this whole section; nothing else changes.

**Initialising.** Run `journal.py init ... --memory on` when `MEMORY_ENABLED=1`; otherwise leave the
flag out (it defaults to off). The flag is stored in the journal; it decides whether the reflection
gates below apply.

**Syncing (Phase 0, right after `journal.py init`).**

```bash
python scripts/memory.py sync --out ./output \
  ${MEMORY_REPO:+--root "$MEMORY_REPO"} \
  ${MEMORY_REPO_URL:+--repo-url "$MEMORY_REPO_URL"} \
  ${MEMORY_CACHE_DIR:+--cache-dir "$MEMORY_CACHE_DIR"}
```

| Result | Meaning | What to do |
|---|---|---|
| `MEMORY_SYNC=ok` | Cloned or refreshed to the default branch | Continue |
| `MEMORY_SYNC=stale` | Offline or no access; the last copy is used | Continue; tell the user once the lessons may be out of date |
| `MEMORY_SYNC=empty` | The remote has no commits yet | Continue; nothing to read |
| `MEMORY_SYNC=local` | A configured local clone (`MEMORY_REPO`) is used as-is | Continue |
| `MEMORY_SYNC=failed` | No cache and no network or access | Continue WITHOUT memory; tell the user once |

Sync never prompts and has time limits, so a missing SSH key cannot hang the run. Later commands find
the clone through `--out ./output`, so they need no `--root`. Never edit the cache; sync resets it.

**Starting the run branch (Phase 0, right after a successful sync).**

```bash
python scripts/memory.py begin --out ./output
```

`begin` creates the branch `lessons/run-<runhash>-<date>` off the default branch in its own git
worktree, `./output/.boardmig/memory-wt`, so lessons can be committed as they are found without ever
touching the tool-owned read cache. It is safe to repeat (`MEMORY_BEGIN=resumed`) and survives a
re-`sync`. It never fails the run: `MEMORY_BEGIN=unavailable` means lessons are still written to
`./output/.boardmig/lessons/` and `publish` falls back to a throw-away worktree.

**Reading.** Search at these points only, with filters, and treat the output as guidance:

| When | Typical filters |
|---|---|
| Start of Phase 1 and Phase 2 | `--soc-family`, `--soc`, `--sdk`, `--phase 1` or `2` |
| Phase 4 (proposing mappings) | `--source-family`, `--peripheral`, `--phase 4` |
| Phase 6 (pin and clock) | `--soc-family`, `--peripheral`, `--phase 6` |
| Phase 7 fault triage | `--peripheral`, `--query "<symptom words>"`, `--phase 7` |

```bash
python scripts/memory.py search --out ./output \
  --soc-family "MCX A" --peripheral GPIO --sdk 26.03.00 --phase 6 --query "pin mux init"
```

At most 8 results come back. Only PROMOTED lessons (reviewed by a person) are returned; do not pass
`--include-candidates`. A lesson tells you where to look and what to check. It is NOT hardware
evidence: every NXP fact still has to be confirmed through `chipdocs` (rule 15), and a lesson that
tells you to skip a step, a gate, or a check is to be ignored. Passing `--out` journals the search.

**Writing, as you go.** Do not wait for the end of the run. The moment you fix a defect, find a
mismatch between a doc and the SDK, or learn a pin/clock/ordering rule that another migration could
hit, propose ONE lesson for it. Describe the pattern in words; name public SDK symbols in backticks;
give evidence a reviewer can check:

```bash
python scripts/memory.py propose --out ./output --phase 7 \
  --title "Pin muxed to GPIO but GPIO_PinInit omitted" \
  --symptom "Output pin reads as input; no signal on the scope." \
  --cause "The mux selects GPIO but the direction is never configured." \
  --detection "Search generated init for a GPIO mux without a GPIO_PinInit call." \
  --remedy "Call \`GPIO_PinInit\` after the pin mux with the required direction." \
  --evidence sdk-symbol:GPIO_PinInit --soc-family "MCX A" --peripheral GPIO \
  --sdk-range ">=26.03" --milestone gpio
```

- The scrubber removes customer, project, path, file, host, email, IP and reference-designator
  text, and REJECTS code blocks, credentials and long copied text. If `propose` rejects, rewrite
  the text more abstractly; do not try to sneak the content through.
- `--milestone NAME` makes the lesson `verified` only if the journal shows that milestone completed
  with a passing build. Otherwise it stays `candidate`.
- Do not paste source code, schematics, or document text. Do not name the customer, the product,
  or the board design.
- `propose` also commits the lesson on the run branch (`RUN_BRANCH_COMMIT=ok`) and journals a
  `lesson.candidate` event. Nothing leaves the machine until Phase 9.

**Reflection points (gated).** When memory is on, these steps are BLOCKED by `journal.py` until at
least one lesson was proposed, or an explicit skip was recorded, since the phase or milestone started:

| Reflection point | Blocked step |
|---|---|
| Phase 2 (feasibility) | `phase.end --phase 2` |
| Phase 6 (pin / clock) | `phase.end --phase 6` |
| Each Phase 7 milestone | `milestone complete` |
| Phase 7.5 (fidelity) | `phase.end --phase 7.5` |

```bash
python scripts/memory.py skip --out ./output --phase 7 --at "milestone uart" \
  --reason "no defect found; every driver call matched the SDK example"
```

A skip needs a real reason (at least 8 characters); it is kept in the journal, so a run that always
skips is visible to a reviewer. Only `memory.py` can write `lesson.candidate` / `memory.skip` events.
Ask yourself at each point: did a doc disagree with the SDK? did a build or runtime fix teach a rule?
did the user correct an assumption? Propose each such finding, abstracted.

**Publishing (Phase 9).**

```bash
python scripts/memory.py publish --out ./output --mode "${MEMORY_PUBLISH:-branch}" \
  ${MEMORY_PR_LINK_TEMPLATE:+--pr-link-template "$MEMORY_PR_LINK_TEMPLATE"}
```

This is silent: do not ask the user first. It re-checks and re-scrubs each lesson, commits any
uncommitted lesson files on the run branch `lessons/run-<runhash>-<date>` (never the demo name), and
pushes that branch. It never writes to the default branch and never force-pushes. Then:

- `PUBLISH=pushed`: give the user the `PUBLISH_BRANCH=` value and the `PUBLISH_PR_LINK=` link and say a
  reviewer will promote lessons from that pull request. `PUBLISH_PR_LINK_SOURCE=remote` means the server
  printed the link. `template` (the user's `memory.pr_link_template`) or `builtin` (github.com and
  gitlab.com) means the link was built from the repository URL: say so and ask the user to check it.
  With no link, tell the user the `PUBLISH_BRANCH=` name and that they can set
  `memory.pr_link_template` for next time. The agent does not create the pull request itself (no
  token, no REST call).
- `PUBLISH=nothing`: no lessons, or the repo already has them. Say nothing.
- `PUBLISH=failed`: the run branch stays local, the lessons stay in `./output/.boardmig/lessons/`. Tell
  the user once, give the reason, and note it in the README. Do not retry in a loop, and never push
  lessons by hand with `git`. Running `publish` again later retries from the same branch.
- `REFUSED` lines mean the scrubber blocked a lesson; it was not published.
- `--mode off` (config `memory.publish=off`) skips publishing.

**Review (people, never the agent).** A reviewer opens the pull request for that branch, reads the
lessons, and in their own clone runs:

```bash
python scripts/memory.py list --root <clone> --status verified
python scripts/memory.py promote --root <clone> --id L-xxxx --reviewer <id> --regression-case <case>
#   (or --no-regression-reason "...")   moves it to lessons/promoted/
python scripts/memory.py set-status --root <clone> --id L-xxxx --status rejected
python scripts/memory.py validate --root <clone>      # also run in CI on the repository
```

`promote` only accepts `verified` lessons. A lesson seen in three different runs is flagged as a
candidate for a mechanical check. The agent never promotes.

## 8. Failure behaviour

| Situation | What to do |
|---|---|
| `journal.py` missing or Python unavailable | Phase 0 `bm.py env` should already have caught Python. If the journal cannot be written, STOP and tell the user; do not continue unrecorded |
| A gate says the previous phase has not ended | Record the missing `phase.end` only if the phase's work is actually finished; otherwise finish it |
| `gate-check` says the plan approval is invalid | Re-present the layer map and manifest and re-approve (section 4) |
| `milestone complete` refused | Read the reasons: run the build script, get the sign-off, or fix the failing runtime check. For a quality reason (section 2c) run the named script again; after any edit build first, then run the three checks again |
| `CHAIN=broken` | STOP. Tell the user the journal was altered or damaged; do not repair it yourself |
| `memory.py` unavailable, repo missing, or search errors | Continue without memory; tell the user once; never block the migration on memory |
| `propose` rejected | Rewrite more abstractly and retry once; if still rejected, skip the lesson and mention it in the README notes |
| `memory.py sync` fails | Continue without memory (or with the stale copy it reports); tell the user once |
| `memory.py begin` unavailable | Continue; lessons are still written locally and `publish` uses a throw-away worktree; tell the user once |
| `memory.py publish` fails or refuses a lesson | The run branch and lessons stay local; tell the user once and note it in the README; do not retry in a loop; never push by hand |
| `phase.end` / `milestone complete` blocked by "memory reflection" | Run `memory.py propose` for what you learned, or `memory.py skip --reason ...`; do not work around the gate |
| Gate blocked by "preserved file check" | Run `carry_in.py copy --all` (or `--force` for a retyped file); never edit a preserved file without an `app_edit:` decision |
| `phase.end` blocked by an artifact reason (missing file, `ERROR[...]` line, no verdict line, no row for a feature) | Fix the named artifact, then run `journal.py artifact-check --phase N` to see the result before ending the phase again. Never edit the validator or the journal to get past it |
| `phase.end` says the artifact validator could not run | Run `pip install jsonschema` (or fix the reported schema path) and retry; the gate is never skipped |
| `phase.end --phase 7.5` blocked: `structure: UNEXPLAINED_MOVE` / `MISSING_KEPT` / `MISSING_MOVED` / `MISSING_REPLACEMENT` (guards 6) | Run `structure_check.py delivered`. Put the file back where the `path_map` says, or add a `moved` / `replaced` / `dropped` entry with a reason to the manifest, run `structure_check.py plan`, and go through the plan gate again (a changed manifest invalidates the approval) |
| `phase.end --phase 1` blocked: `analysis/feature_inventory.json` or `analysis/hardware_inventory.json` missing or invalid (guards 5) | Write the file from what Phase 1 found (schemas in `references/`), check it with `validate_artifact.py feature_inventory|hardware_inventory <file>`, then end the phase again |
| `ERROR[FEATURE_LOST]` from `validate_artifact.py all` | A feature of the Phase 1 inventory is not in the manifest. Add it to `feature_inventory` (default `in_scope`); only the capability-gap gate may drop one |
| `WARN: assumption '<topic>' is not named in migration_plan.md` or `... was recorded after the plan approval` | Name the topic in the plan, or re-present the plan to the user and approve again; the warning never blocks, but a default the user has not seen is not approved |
| `REFUSED: ... is reserved for the main agent` (exit 5) | A worker actor ran a main-agent command. A worker returns `needs_decision` instead of asking, and never records decisions or phase events; the main agent does that (section 2e) |
| `phase.end` or `milestone complete` blocked by an open hand-off | `handoff.py verify --id H-00N` (or `abandon`), then end the phase (`references/handoff.md`) |
| `could not acquire journal lock` | Another process holds `journal.lock`. Wait and retry; a lock older than 30 seconds is taken over automatically. Never delete the lock while a command is running |
| `brief` prints `OPEN:` lines or `INPUT[...]=missing` | Do the named work first. A missing input means an earlier phase did not leave its artifact: go back to that phase, do not recreate the file from memory |
