# Board Migrator - Session Journal and Shared Memory (Design)

---

## 1. Purpose and non-goals

### 1.1 Purpose

A migration is a long, multi-phase run (Phases 0-8) that spans many tool calls and, in practice,
more than one agent session. Before this change, all run state lived in the model's context and in
loose files under `./output/`. That caused four recurring problems:

| Problem | Effect |
|---|---|
| A new session could not tell where the previous one stopped | Work was redone, or phases were skipped |
| Answers to user questions lived only in chat history | The same question was asked again after a restart |
| The Phase 4 approval was a sentence in a chat | Nothing tied it to the files the user actually saw |
| Fixes for hard defects were forgotten at the end of each run | The next migration hit the same defect |

This design adds two small, separate tools:

- **Session journal** (`scripts/journal.py`): an append-only, hash-chained record of the run. It
  gives resume, decision recall, hash-bound approvals, and milestone bookkeeping.
- **Shared memory** (`scripts/memory.py`): a reviewed library of short, scrubbed lessons, kept in a
  plain Git repository, searched with hard filters and used only as guidance.

### 1.2 Non-goals

- It is not a security boundary. See section 2.
- It does not change any sub-skill. The orchestrator records events around sub-skill calls.
- It does not add a server or a database service. The only network use is `git` inside
  `memory.py sync` and `memory.py publish`, and both fail soft.
- It does not replace `chipdocs` as the source of NXP hardware facts (rule 15).
- It does not store source code, schematics, or customer data in shared memory.

---

## 2. Trust model

The agent runs the scripts. Anything the agent can call, the agent could in principle call wrongly
or skip. So the journal is:

- an **audit trail** (what happened, in order, tamper-evident), and
- a **resume aid** (enough state for a fresh session to continue safely).

It is **not** a lock. Host-owned enforcement is deferred.

What the design does to keep the record honest:

| Mechanism | What it gives |
|---|---|
| Event source tag `src=script` vs `src=agent` | A reader can tell which facts the script computed itself (file hashes, tree hashes, build results) from facts the agent reported |
| Script-only event types | `emit` accepts only a fixed list of agent-reportable types, so `build.result`, `approval`, `decision` and `milestone.*` can only come from the dedicated subcommands |
| Build results journaled by the build scripts | `bm.py build` calls `journal.py build-result` after verifying the artifact, so a "passing build" is observed, not claimed |
| Hash chain | Editing or deleting an earlier event breaks every later hash; `verify` and `resume` detect it |
| `head_hash` and `event_count` in `run_state.json` | Truncation of the journal tail is detected |
| Approvals bound to artifact hashes | An approval is valid only while the approved files are unchanged |
| Guard refusals | `phase.start`, `phase.end`, and `milestone complete` refuse out-of-order or unsupported transitions |

What it does not stop: an agent that edits `journal.jsonl` and recomputes the whole chain and the
head hash; or one that never calls the tool. Rule 17 and the failure table tell the agent to stop
and report in those cases, and the chain makes the first kind of tampering visible to a human.

---

## 3. Layout

```text
./output/
  .boardmig/
    journal.jsonl        append-only event log (source of truth)
    run_state.json       derived summary + head_hash + event_count
    journal.lock         short-lived lock file during a write
    journal.jsonl.<time>.bak   journal retired by `init --force-new`
    memory.json          where 'sync' put the knowledge repo clone (root, status, head)
    lessons/             locally proposed lessons (Markdown)
  <DEMO_NAME>/           the migrated project (unchanged)
  ...
~/.boardmig/memory/<hash>/  tool-owned clone of the knowledge repository (or memory.repo_path)
  lessons/candidates/    exported candidate and verified lessons
  lessons/promoted/      lessons promoted by a reviewer
```

`./output/.boardmig/` is created by `journal.py init`. Nobody edits it by hand.

---

## 4. Session journal

### 4.1 Format

One JSON object per line, UTF-8, LF line endings. Each event has:

| Field | Meaning |
|---|---|
| `seq` | 1-based sequence number |
| `ts` | UTC timestamp |
| `type` | Event type (4.2) |
| `phase` | One of `0 1 2 3 4 5 6 7 7.5 8`, where relevant |
| `src` | `script` or `agent` |
| `data` | Type-specific fields |
| `prev` | Hash of the previous event (the first event uses 64 zeros, `GENESIS`) |
| `hash` | SHA-256 of the canonical JSON of the event without `hash` |

Writes take a lock file, append one line, flush, and `fsync`. `run_state.json` is rewritten after
each append and is only a cache: it can always be rebuilt from the journal.

### 4.2 Event types

| Type | Written by | Notes |
|---|---|---|
| `run.init` | `init` | demo name, source, SDK, config hash, tool versions, `scrub_terms`, `target_is_evk`, skill version, `guards` (version of the guard set), `memory` (on/off) |
| `phase.start`, `phase.end`, `phase.skip` | `emit` | guarded (4.3) |
| `artifact.write` | `emit --artifact` | the script hashes the file itself |
| `artifact.check` | `phase.end` / `artifact-check` (script-only) | `src=script`; result (pass/fail), reasons, artifact hashes, feasibility verdict, manifest features |
| `decision` | `decision` | topic, question, options, answer (verbatim) |
| `approval` | `approve` | gate, verbatim answer, accepted/rejected, bound artifact hashes |
| `milestone.start`, `milestone.complete` | `milestone` | complete records `tree_hash` |
| `build.result` | `build-result` (called by build scripts) | `src=script`, pass/fail, artifact |
| `flash.done`, `flash.skipped` | `emit` | physical side effect record |
| `memory.search` | `memory.py` / `emit` | links memory activity to the run |
| `lesson.candidate`, `memory.skip` | `memory.py` (script-only) | a lesson was proposed; or a reflection point produced none, with the reason |
| `memory.sync`, `memory.begin`, `memory.publish` | `memory.py` (script-only) | refresh result and head; run branch created; branch name, file count and pull-request link of a publish |
| `carry.copy`, `carry.verify` | `carry_in.py` (script-only) | preserved files copied (hashes) and re-verified |
| `assumption` | `assumption` | topic, text, basis: a default taken and announced instead of asking (guards-independent) |
| `phase.checkpoint` | `phase.end` / `phase.skip` (script-only, guards >= 5) | `src=script`; after_phase, next_phase, hash of `.boardmig/checkpoint.txt`, hashes of the next phase's inputs |
| `handoff.open`, `handoff.close` | `handoff.py` (script-only) | `src=script`; open: id, worker, mode, work order hash, snapshot hash and file count, supersedes; close: outcome (accepted, rejected, needs_decision, blocked, abandoned), violations, questions |
| `debug.budget` | `debug_budget.py` (script-only) | `src=script`; result (continue or stop), reason (`max_iterations`, `wall_clock`, `no_progress`), iterations and minutes used with their limits, a hash of the last failure signature. A stop is written once; later `check` calls do not repeat it. `journal.py brief` prints the latest as `DEBUG_BUDGET=` |
| `disclaimer.shown` | `journal.py disclaimer` (script-only) | `src=script`; sha256 of the launch notice text (`references/disclaimer.md`) and the host name. The event also holds the user's answer and the outcome (`accepted` or `declined`; guards 11). One event per session, so a resumed session asks again. Since guards 11 it is a gate: `phase.start` is refused until the latest event is accepted. `brief` prints `DISCLAIMER_SHOWN=` and `DISCLAIMER_ACCEPTED=` |
| `structure.check` | `journal.py emit phase.end 4 / 7.5` (guards >= 6) and `structure_check.py` (script-only) | `src=script`; scope (plan or delivered), result (pass, fail, skipped), counts of kept / moved / replaced / dropped / unmapped source files, SHA-256 of the manifest and the layer map, and for a delivered check the tree hash of the project. `brief` prints the latest as `STRUCTURE_CHECK=` |
| `config.resolved` | `journal.py config-resolved` (script-only, guards >= 7) | `src=script`; outcome (found, updated, generated, declined), the config path, its SHA-256 (a later `resume` warns when the file changed), with guards >= 10 the user's approving answer (`--answer`; `phase.end 0` is refused without it or when the file changed after it) and, for a drafted config, how many values came from each source (user, detected, derived, default). `brief` prints `CONFIG_RESOLVED=` and `CONFIG_SIGNOFF=` |
| `inputs.indexed` | `journal.py inputs-indexed` (script-only, guards >= 8) | `src=script`, phase 1; outcome (indexed, none), counts (docs, pages, ok, partial_text, needs_ocr, incomplete, error), SHA-256 of `inputs_index/index.json`, a note. `phase.end 1` needs this event; `none` (the user gave no documents) passes with a warning. `brief` prints `INPUTS_INDEXED=`; `resume` warns when the index or an indexed file changed |
| `install.probe` | `journal.py install-probe` (script-only, guards >= 13) | `src=script`, phase 0; outcome (none_missing, installed, installed_reload, declined, not_windows), the hash of the saved `bm.py probe` output when given, a note. `phase.end 0` needs this event; `installed_reload` and `declined` pass with a warning. `brief` prints `INSTALL_PROBE=` |
| `sdk.ready` | `journal.py sdk-ready` (script-only, guards >= 7) | `src=script`; outcome (already_registered, installed_local, installed_archive, installed_remote, declined, no_mcp), the SDK path, the path the MCUXpresso extension reports, a note. `phase.end 0` needs this event and `config.resolved`; `declined` and `no_mcp` pass with a warning. `brief` prints `SDK_READY=` |
| `clock.runtime` | `clock_runtime.py compare` (script-only) | `src=script`; result (pass, fail, skip), wanted and found core clock in Hz, hash of the ELF that ran. Advisory, not a gate. `brief` prints the latest as `CLOCK_RUNTIME=` |
| `note`, `error` | `emit` | free text |

Events written by a worker (`--actor worker:<name>`, see 4.10) carry an `actor` field; events of the main
agent carry none, so chains written before 6b verify unchanged.

`emit` refuses types outside its allowed list (phase.\*, artifact.write, flash.\*, note, error,
memory.search); `assumption` has its own command and `phase.checkpoint` is script-only. `lesson.candidate` and `memory.skip` can only be written by `memory.py`, so an agent
cannot fake a reflection.

### 4.3 Guards

| Guard | Rule |
|---|---|
| Phase order | A phase cannot start until the previous one has ended or been skipped (with a reason) |
| Plan approval | From Phase 5 onwards, a VALID plan approval must exist |
| Phase 4 end | Cannot end without the plan approval |
| Phase 7 end | Cannot end while a milestone is open |
| Phase 7.5 start | All milestones complete |
| Phase 7.5 / Phase 8 | `fidelity_report.md` must exist in `./output/` |
| Milestone complete | Needs (a) a `src=script` passing `build.result` after the milestone started, (b) runtime not `fail`, (c) a `gate.approve milestone:<name>` or the decision topic `milestone_signoff_opt_out` |
| One open milestone | A second `milestone start` is refused while one is open |
| Preserved files (guards >= 2) | `phase.end 7` and `phase.start 7.5` re-run `carry_in.check`: every `preserve` file must have been carried by `carry_in.py` and be unchanged (an `app_edit:<path>` decision waives one file) |
| Reflection (guards >= 2, memory on) | `phase.end` for Phases 2, 6 and 7.5, and every `milestone complete`, need a `lesson.candidate` or `memory.skip` event written since that phase or milestone started |
| Phase 9 | `phase.end 9` needs a `memory.publish` event when memory is on; with memory off the phase is skipped with a reason |
| Artifact gates (guards >= 3) | `phase.end` for Phases 1, 2, 3, 4, 6 and 7.5 runs `validate_artifact.py` (a subprocess, so the journal stays stdlib-only) and checks the files that phase must produce: P1 `analysis/source_summary.md` and `analysis/net_pin_map.json`; P2 `feasibility.md` with a verdict line; P3 `layer_map.json`; P4 `layer_map.json`, `migration_manifest.json`, `migration_plan.md` and the approval hash; P6 `pin_info.json` plus the four pin/clock files in the project; P7.5 `fidelity_report.md` with one table row per manifest feature. The outcome is journaled as `artifact.check`. `journal.py artifact-check --phase N` runs the same checks without ending the phase. A missing validator or `jsonschema` fails the gate with an install hint |
| Phase 1 inventories (guards >= 5) | `phase.end 1` also needs a valid `analysis/feature_inventory.json` and `analysis/hardware_inventory.json` (`validate_artifact.py` kinds `feature_inventory`, `hardware_inventory`); `validate_artifact.py all` reports `FEATURE_LOST` when a Phase 1 feature is missing from the manifest |
| Phase checkpoint (guards >= 5) | `phase.end` / `phase.skip` write `.boardmig/checkpoint.txt` (the brief for the next phase) and a `phase.checkpoint` event |
| Structure (guards >= 6) | `phase.end 4` runs `structure_check.py plan` and only warns (`WARN: structure: ...`); `phase.end 7.5` runs the delivered check on the current project and is blocked by `UNEXPLAINED_MOVE`, `MISSING_KEPT`, `MISSING_MOVED`, `MISSING_REPLACEMENT` and any plan error (CRITICAL RULE 21). No source folder: result `skipped` |
| Input index (guards >= 8) | `phase.end 1` needs the `inputs.indexed` event, an index that is still on disk with no unfinished document, and every `{doc, page}` citation of `analysis/net_pin_map.json`, `analysis/hardware_inventory.json` and `analysis/feature_inventory.json` must resolve to a page of the index (document not in the index, page beyond the end, a `doc` without `page` block). `needs_ocr` and `error` documents and `--none` warn only |

A refused call exits 1 and prints reasons. `gate-check --phase N` runs the same check without
writing anything.

### 4.4 Approvals bound to hashes

`approve --gate plan` stores the SHA-256 of `layer_map.json` and `migration_manifest.json`. An
approval is **VALID** only while both hashes still match the files on disk. If the user corrects
the layer map, or Phase 7 flips a capability gap in the manifest, the approval becomes **INVALID**,
`gate-check` fails for later phases, and the agent must re-present and re-approve. This closes the
gap where "the user approved the plan" referred to files that later changed.

### 4.5 Decisions

`decision --find TOPIC` returns the recorded answer (`DECISION_FOUND=1`, `DECISION_ANSWER=...`).
The agent checks it before every material `AskUserQuestion` and records the user's answer verbatim
afterwards. This makes a restart silent about questions already settled. The Phase 4 presentation
lists recorded decisions so the user can see and correct them.

### 4.6 Resume protocol

`journal.py resume` prints a bounded context pack (it does not dump the journal):

1. **Position:** last completed phase, current phase, open milestone.
2. **Decisions:** topic and answer, newest wins.
3. **Approvals:** each with VALID or INVALID and the reason.
4. **Side effects:** flashes done, with "never re-flash without asking".
5. **Environment drift:** SDK fingerprint, tool versions, and config hash compared with `run.init`.
   Each change prints a `DRIFT:` line.
6. **Tree reconciliation:** current project tree hash vs the last completed milestone's `tree_hash`;
   a mismatch means out-of-band edits.
7. **Last 10 events.**
8. **Suggested next action.**
9. **Pointer to `brief`.** `journal.py brief --phase N` (read-only) is the compact context of one
   phase: decisions and assumptions that apply, approvals with validity, input artifacts with their
   hashes or `missing`, milestone state, open items, and the reference file to read
   (`references/phases/phase_N.md`). Every `phase.end` stores the brief of the next phase in
   `.boardmig/checkpoint.txt`. `resume` plus `brief` is everything a new session needs.
10. **Assumptions.** `resume` lists the agent's recorded defaults (`assumption` events) in their own
   section, separate from user decisions. Two non-blocking `WARN:` lines guard against drift between
   the journal and the approved plan: a recorded assumption that `migration_plan.md` does not name,
   and one recorded after the plan approval (the user approved the plan, not the journal). `brief`
   prints the same warnings with `WARN_COUNT`; `phase.end 4` and `artifact-check --phase 4` (guards 5)
   print the first kind and store it in the `artifact.check` payload. No gate reads assumptions.

Chain verification runs first. If the chain is broken, resume exits 4 and prints `CHAIN=broken`.
If only the final line is torn (a crash mid-write), the report says so and `resume --repair-tail`
removes just that line.

The agent then tells the user where the run stands, asks whether to continue, and treats listed
decisions as settled.

### 4.7 Step classes on resume

| Class | Examples | Behaviour on resume |
|---|---|---|
| Idempotent | reading files, config load, `layer_map` generation, build | Safe to repeat |
| Re-derivable | pin and clock generation, plan text | Repeat if inputs changed; otherwise reuse artifacts |
| Physical | flash, erase | Never repeated without asking; `flash.done` records it |
| Human | approvals, sign-offs | Reused only while VALID; otherwise re-asked |

### 4.9 Exit codes

| Code | Meaning |
|---|---|
| 0 | OK |
| 1 | Guard failure (reasons printed) |
| 2 | Usage error |
| 3 | No journal |
| 4 | Chain broken |
| 5 | A worker actor tried a main-agent command (`journal.py`, `handoff.py`) |
| 6 | Journal exists (`init` without `--force-new`) |
| 8, 9 | `handoff.py verify`: the worker needs a user decision, or is blocked |

### 4.10 Actors, hand-offs and concurrent writers (6b)

`journal.py --actor main|worker:<name>` (or `BOARDMIG_ACTOR`) names the caller. A worker may read
(`brief`, `gate-check`, `artifact-check`, `verify`, `state`, `decision --find|--list`,
`assumption --list`) and `emit` `artifact.write`, `note` and `error`; every other command is refused with
exit code 5. This guards against mistakes only: a caller set on cheating can use the library, which is why
`handoff.py verify` audits the journal after the fact (a worker event outside the allowed types, or a
privileged main-agent event while a subagent was working, rejects the hand-off). While a hand-off is open,
`phase.end` of its phase and `milestone complete` in phase 7 are refused.

Concurrent writers (a worker, the build script, the main agent) are handled by `journal.lock`: created
exclusively, re-entrant inside one process, taken over by a single winner when older than 30 seconds, and
held by `init --force-new`, `resume --repair-tail` and the state-file write as well. Temporary files carry
the process id and a random suffix. A reader that sees a damaged last line while the lock exists waits and
reads again before reporting it. `tests/test_concurrency.py` runs parallel emits, decisions and state
refreshes through subprocesses and checks the chain, the event count and the temporary files.

---

## 5. Shared memory

### 5.1 What a lesson is

A lesson is a short Markdown file with flat front matter (values are JSON) and four sections.

```text
---
id: "L-3f9a1c"
title: "Pin muxed to GPIO but GPIO_PinInit omitted"
status: "verified"
soc_family: ["MCX A"]
peripherals: ["GPIO"]
source_family: []
sdk_range: ">=26.03"
evidence: ["sdk-symbol:GPIO_PinInit"]
seen_runs: 1
...
---
## Symptom
## Cause
## Detection
## Remedy
```

Lessons describe patterns in words. They name public SDK symbols only (in backticks). They never
contain customer names, paths, code, or document text.

### 5.2 Lifecycle

```text
candidate --verify--> verified --promote (human)--> promoted
    \                     \                            \
     +--- rejected         +--- rejected                +--- superseded / expired
```

| Status | How reached | Retrieval label |
|---|---|---|
| candidate | `propose` | CANDIDATE (unverified) |
| verified | `propose --milestone NAME` and the journal shows that milestone completed with a passing build | VERIFIED (provisional) |
| promoted | a human reviewer runs `promote`; requires `--regression-case` or `--no-regression-reason` | PROMOTED |
| superseded, expired, rejected | `set-status` | not returned |

The agent can propose; it can never promote. `promote` accepts only `verified` lessons. Only
`promoted` lessons reach a run by default; the CANDIDATE and VERIFIED labels appear only when
`--include-candidates` is passed (reviewers and experiments).

### 5.3 Scrubber

The scrubber is deterministic (no model call). `propose` and `export` both run it.

| Input | Treatment |
|---|---|
| Customer terms: journal `scrub_terms`, the source folder name, the demo name | Removed |
| Paths, filenames, URLs, emails, hostnames, IP addresses, reference designators | Removed |
| Backticked identifiers not recognised as public SDK symbols | Replaced |
| Code fences, credentials, long tokens, very long lines, over-length text | **Rejected** |

After scrubbing it re-checks the result. `export` refuses any lesson the scrubber would still change.
A rejection tells the agent to rewrite more abstractly; the agent must not try to bypass it.

### 5.4 Retrieval

`memory.py search` rules:

- Hard filters: `--soc-family`, `--soc`, `--peripheral`, `--source-family`, `--sdk` (range match).
- `--phase` is **informational only**, not a filter. A lesson found in Phase 7 is still relevant to
  a Phase 6 search; the phase is journaled for analysis.
- Ranking: SQLite FTS5 over title and sections; if FTS5 is unavailable, a token-overlap fallback.
- Only PROMOTED lessons are returned by default. `--include-candidates` adds verified and candidate
  lessons, labelled; the agent does not use it.
- At most 8 results by default (max 20), each labelled with its status.
- Output ends with a note: guidance, not evidence (rule 15).

SQLite is used only for ranking: an in-memory FTS5 table is built from the matching lesson files on
each search, so there is no index file to keep in sync. The lessons themselves are files.

### 5.5 Knowledge repository (Git)

The shared store is a plain Git repository (its URL is set with `memory.repo_url`; there is no default) with `lessons/promoted/` and
`lessons/candidates/`. Git is used by exactly two commands, both non-interactive (no prompts,
SSH `BatchMode`, time limits) and both fail soft.

**`sync` (Phase 0)** keeps a tool-owned clone:

| Situation | Result |
|---|---|
| First use | Clone into `~/.boardmig/memory/<hash of url>` (or `memory.cache_dir`) |
| Later runs | `fetch`, then reset the cache to the remote default branch, discarding local edits and untracked files |
| Offline, no access | `MEMORY_SYNC=stale`: keep using the last copy |
| No cache and no access | `MEMORY_SYNC=failed`: memory is off for this run |
| Remote has no commits | `MEMORY_SYNC=empty`: nothing to read |
| The cache folder was not created by `sync` (no marker) | Refuse to reset it, so a person's own clone is never wiped |
| `memory.repo_path` or `$BOARDMIG_MEMORY_REPO` set | Use that local clone as-is, no git |

The location is written to `./output/.boardmig/memory.json`, so `search`, `export`, `publish` and
`list` need no `--root`. Resolution order for the repo: `--root`, `$BOARDMIG_MEMORY_REPO`, the
location recorded by `sync`.

**`begin` (Phase 0)** creates the run branch `lessons/run-<runhash8>-<date>` from the remote default
branch in a persistent worktree, `./output/.boardmig/memory-wt`. The read clone is never switched off
the default branch. The branch name uses the run hash, not the demo name, because the demo name can
identify a customer. `begin` is idempotent, the worktree survives a re-`sync` (`memory.json` keeps
`run_branch` and `worktree`), and failure is soft. **`propose`** writes the lesson to
`./output/.boardmig/lessons/`, copies it into the worktree and commits it there, so lessons are
recorded as they are found. **`skip --reason`** journals why a reflection point produced no lesson.

**`publish` (Phase 9)** shares this run's lessons, silently and only to a review branch:

1. Fetch; fail soft if the remote is unreachable or has no commits.
2. Use the run worktree (or, when `begin` was not run, a throw-away worktree on the same branch name).
3. `export` into the worktree (re-scrub; merge `seen_runs` into a lesson that already exists; at three
   different runs flag `validator_candidate`).
4. Accept only changes matching `lessons/{candidates,promoted}/L-<hex>.md`, refuse any new file under
   `lessons/promoted/`, and re-validate each changed lesson. Anything else aborts the publish.
5. Commit anything not yet committed with the user's own git identity (a placeholder identity only if
   none is configured) and push the branch. Never force, never the default branch.
6. On success remove the worktree and the local branch and record `memory.publish` (branch, file
   count, pull-request link) in the journal. On failure keep both so a later `publish` retries.
7. Print `PUBLISH_PR_LINK=`: the URL the server printed in its `remote:` lines when there is one
   (`PUBLISH_PR_LINK_SOURCE=remote`), otherwise a link built from the clone URL with the user's
   `memory.pr_link_template` (`template`) or, for github.com and gitlab.com, a built-in style
   (`builtin`); both are to be checked by the user. With none of these there is no link and the
   branch name is printed. The agent does not call a REST API and holds no token.

A person opens the pull request. Nothing the agent does can change the default branch.

**Why the clone is shared (decision 2026-12-03, kept as it is).** One tool-owned clone per repository URL
serves every project. Reasons: one fetch per run, offline use from the last copy, less code, and the
behavior is covered by the tests in `tests/test_memory_git.py`. `memory-wt` gives each project its own run
branch, and the lessons are also kept in `output/.boardmig/lessons`, so the clone is not the only copy.
Revisit when: an `output/` folder is moved or archived (the worktree `.git` file points into the home
folder), runs happen in parallel (`sync` runs `checkout -f -B` and `clean -fdq` on the shared clone), or the
home folder is restricted. A cheaper middle step if it is ever needed: `begin` and `publish` rebuild the
branch from `.boardmig/lessons` when the cache is gone.

### 5.6 Enablement and configuration

Memory is OFF by default. It is on only when `memory.enabled` is true (the team repository is then
used); the environment variable `BOARDMIG_MEMORY=off` forces it off. The Phase 0 config the agent
generates writes `"memory": {"enabled": false}` explicitly. `memory.publish` is `branch` (default) or `off`.
If git, the network or the repository is unavailable, the migration continues and tells the user
once. Rule 18 and section 7 of the protocol describe the agent side.

### 5.7 Who does what

| Who | When | What |
|---|---|---|
| Team lead | Once | Create the repo with `lessons/promoted/` and `lessons/candidates/`; protect the default branch (pull request plus approval); add CODEOWNERS on `lessons/promoted/` naming the reviewers; run `memory.py validate --root .` in CI |
| Migration user | Once | Make sure `git` works against the repo over SSH; add customer and product names to `memory.scrub_terms` |
| Agent | Phase 0 | `sync`, then `begin`; tell the user if the copy is stale or memory is off |
| Agent | Phases 1, 2, 4, 6, 7 | `search` promoted lessons; use them as hints only |
| Agent | As it works | `propose` one scrubbed lesson per finding (`verified` only if the journal proves the milestone); at Phases 2, 6, 7.5 and each milestone either propose or `skip --reason` (gated) |
| Agent | Phase 9 | `publish` the run branch; give the user the branch name and the pull-request link |
| Reviewer | Per pull request | Read each lesson (cause correct, remedy safe, generic, nothing customer-specific); `list --status verified`; `promote` with a regression case or a written reason, or `set-status rejected`; push to the branch; CI runs `validate`; merge |
| Anyone | Later | `git pull` is not needed: the next run's `sync` refreshes the cache |

CODEOWNERS and branch protection matter: `--reviewer` is free text and `promote` is a local script,
so the repository settings, not the script, decide who can put a lesson into `promoted/`.
`validate` backs this up by refusing a "promoted" lesson with no reviewer, no regression case or
reason, or no passing build.

---

## 6. Fit with the existing phases

The full table is in `board-migrator/references/phases.md` (the index of the per-phase files in
`references/phases/`). In short:

| Phase | Journal | Memory (if enabled) |
|---|---|---|
| 0 | resume or `init --memory on|off`; `phase.start 0` | `sync` the knowledge repo, then `begin` the run branch |
| 1, 2 | `gate-check`, `phase.start/end`, artifacts, decisions | search with SoC filters; reflect before `phase.end 2` |
| 3 | same; layer map artifact | none |
| 4 | decisions listed; `approve --gate plan`; `phase.end 4` | search for mapping hints |
| 5 | `gate-check` requires VALID approval | none |
| 6 | artifacts | search for pin/clock hints; reflect before `phase.end 6` |
| 7 | `carry_in.py copy`; `milestone start/complete`, build results, `flash.*`, sign-offs | search at fault triage; `propose` (committed on the run branch) or `skip` before each `milestone complete` |
| 7.5 | requires all milestones complete and the preserved files intact | reflect before `phase.end 7.5` |
| 8 | `verify` | none |
| 9 | `phase.start/end 9` (skipped with a reason when memory is off) | `publish` (push the run branch, print the pull-request link) |

Build scripts feed `build.result` automatically when `<project>/../.boardmig/journal.jsonl`
exists. They never change their own exit code because of the journal.

---

## 7. Configuration

`migration_config.json` gains an optional block (schema in `references/migration_config.schema.json`).
Every key is optional; with no block at all, memory is ON with these defaults:

```json
"memory": {
  "enabled": true,
  "repo_url": "ssh://git@git.example.com/<org>/aefms-knowledge-base.git",
  "publish": "branch",
  "scrub_terms": ["AcmeCorp", "ProjectFalcon"]
}
```

| Key | Meaning |
|---|---|
| `enabled` | `false` turns memory off. Environment override: `BOARDMIG_MEMORY=off` |
| `repo_url` | Knowledge repository to clone (default above) |
| `repo_path` | Use an existing local clone as-is instead of cloning (reviewers, tests, offline). Falls back to `$BOARDMIG_MEMORY_REPO` |
| `cache_dir` | Where `sync` keeps its clone (default `~/.boardmig/memory/<hash of repo_url>`) |
| `publish` | `branch` (default) or `off` |
| `scrub_terms` | Extra words the scrubber removes (the source folder name and demo name are always removed) |

`load_config.py` exports `MEMORY_ENABLED`, `MEMORY_REPO_URL` (when no local clone is configured),
`MEMORY_REPO` (only when a local clone is configured and exists), `MEMORY_CACHE_DIR`,
`MEMORY_PUBLISH`, `MEMORY_SCRUB_TERMS_COUNT` and `MEMORY_SCRUB_TERM_<i>`. The agent passes each
scrub term to `journal.py init --scrub-term`.

---

## 8. Testing

| Suite | Count | Covers |
|---|---|---|
| `tests/test_journal.py` | 23 | chain, tamper and truncation detection, torn-tail repair, guards, approval invalidation, decisions, milestone refusals, drift, tree reconciliation |
| `tests/test_phase_brief.py` | 44 | the Phase 1 inventory gate (guards 5, older guards unaffected), `assumption`, assumption drift warnings (resume, brief, phase 4, older guards), `brief` (keys, bounds, ASCII, read-only, open items, approvals), the phase-end checkpoint, a new session continuing from disk |
| `tests/test_docs_links.py` | 7 | the per-phase files exist and are listed in the index, the links in SKILL.md and the docs resolve, SKILL.md stays under 500 lines, the phase text is ASCII |
| `tests/test_artifact_gates.py` | 29 | per-phase artifact gates, `artifact-check` command, `artifact.check` cannot be forged, old journals not blocked, new runs record `guards: 3`, validator unavailable fails closed |
| `tests/test_memory.py` | 25 | scrubber accept/reject cases, lifecycle, verification against the journal, filters, phase-not-a-filter, caps and labels, export merge, validator flag, FTS fallback |
| `tests/test_carry_in.py` | 21 | byte-exact copy (CRLF, binary), both layer-map schemas and globs, refusal of non-preserve files, idempotent re-copy and `--force`, tamper and missing-file detection, `app_edit:` waiver, journal gates (phase 7 end, old journals not blocked), reflection gates and Phase 9 |
| `tests/test_memory_git.py` | 32 | sync (first clone, resync that discards local edits, offline fallback, unreachable remote, empty remote, refusal to reset a folder it does not own, local root); publish (new branch only, default branch untouched, branch name does not leak the demo name, twice is a no-op, fails soft, scrubber refusal); run branch (`begin` idempotent and soft, survives a re-`sync`, `propose` commits, two lessons are two commits, failed publish keeps the branch for a retry, server and derived pull-request links, `skip`); `list`; stricter `validate`; `load_config` memory defaults and overrides. Every git path runs against a local bare repository |
| `tests/test_handoff.py` | 45 | the actor guard (every privileged command refused, reads allowed, environment variable, invalid actor), `handoff.py` create (order, prompt, snapshot, script event, delegable phases, one open hand-off, bad arguments, decisions copied), verify (honest result accepted, artifact gate run by the script, wrong hash, missing output, out-of-scope and deleted files, protected paths, edited order or snapshot, main and worker events audited, invalid result), questions going up (`needs_decision`, decision after the close, re-dispatch, blocked), abandon, status, brief and resume, and the `work_order` / `handoff_result` validator kinds |
| `tests/test_concurrency.py` | 12 | parallel emits and decisions keep the chain valid, stale lock takeover by one winner, `emit`, `resume --repair-tail` and `init --force-new` wait for a held lock, re-entrant lock, parallel state writes leave no temporary files, a damaged tail is reported quickly without a writer and waited out with one |
| `tests/test_structure_check.py` | 66 | the `path_map` check (four statuses, folder and glob entries, most specific wins, layer-map conflicts and implicit drops, malformed entries, rename suggestion, missing manifest or source), the delivered check (unexplained move, missing kept, moved and replaced files, dropped file still present), the STM32 fixture, the schema, `structure_map.md` and the command line, the guards-6 gates at phase 4 and 7.5, older guards unaffected, and the `carry_in.py` destinations |
| `tests/test_init_config.py` | 116 | the config finder (order, ambiguity, no recursive search), the one-level workspace scan, the draft (provenance, no invented value, MCP and PATH detection, toolchain filter, Config Tools, memory off), `write` (never overwrites, `--update` with a backup, invalid file kept, schema and path checks, nothing written into the source project or the docs) |
| `tests/test_sdk_check.py` | 34 | registered, local, archive, missing and no-server cases of the EVK SDK check, path matching (outer and inner folder, case, slashes), the saved repository list |
| `tests/test_config_gate.py` | 41 | the guards-7 gate (`phase.end 0`), `config-resolved` and `sdk-ready`, brief lines, the resume warning, the memory-off default of `init`, the `bm.py config` dispatch |
| `tests/test_config_signoff.py` | 18 | the guards-10 sign-off: a missing or non-approving answer is refused, the answer and hash are in the event, `phase.end 0` refuses a missing answer or a changed or missing file, a new sign-off passes, `declined` needs none, older guards are not gated, the brief line, the text of the stop |
| `tests/test_inputs_index.py` | 45 | the page index: text, Markdown, HTML and generated PDFs, search (all terms, `--any`, by document and role), page and outline, citations by name, id and prefix, the page rules, `check-citations`, resume after a time budget, the shared cache, the no-FTS5 fallback, needs-OCR and broken PDFs, the pypdf install hint, `bm.py inputs` |
| `tests/test_inputs_gate.py` | 33 | the guards-8 gate (`phase.end 1`), `inputs-indexed` (also `--none`, unfinished index, worker refused), citation errors, the brief line, resume drift warnings, older guards not gated, the inventory `citations` schema, the config `index.cache_dir` |
| `tests/test_inputs_tables.py` | 77 | the netlist parsers (KiCad, Telesis, Protel, IPC-D-356), the BOM parser (CSV, XLSX, DNP rows, refdes ranges), table classification, build and resume, the lookups (`net`, `pin`, `part`, `search`), the PDF leads, `check-citations` for netlist and BOM citations, the unverified list and its hash, the `validate_artifact.py` reliability checks, the `bm.py inputs tables` dispatch |
| `tests/test_tables_gate.py` | 35 | the guards-9 gates: `phase.end 1` (reliability and citations), the plan approval and the unverified list (stale, unbound, empty), `phase.end 4`, the Phase 6 start gate, the brief lines, the resume warning, older guards not gated, the new config keys |
| `tests/test_inputs_sdk.py` | 72 | the SDK structure index on a small SDK of the real layout: the parsers (example.yml incl. multi-key files, prj.conf, board and chip files), finding the SDK root (outer folder, inner folder, journal), build (counts, structure only, SDK unchanged), the lookups (`board`, `device`, `driver`, `example`, `search`, `status --verify`), the SVD hook, the brief line and resume warnings (guards 9, older guards not affected), the `bm.py inputs sdk` dispatch |
| End-to-end dry run | 1 | a full scripted run through phases with a real `build_project` journaling a `src=script` build result |
| `tests/test_e2e_replay.py` | 35 | replay of a RECORDED real run (STM32 video streaming port to the FRDM-MCXN947, 103 events): the chain, the derived state, the artifact checks of phases 1, 2, 3, 4 and 7.5, the gates of phases 5 and 8, the golden event sequence, replay from two different folders, a re-trim that gives the recording back, and 9 tamper cases. Needs no model, network, board or SDK |
| `tests/test_e2e_local.py` | 34 | the same project run through the scripts from a local folder named by `AEFMS_E2E_ROOT` (about 2 minutes); skipped when the folder is missing, `off` turns it off |
| `tests/test_install_probe.py` | 58 | the install probe: `bm.py probe` findings against fake tools and a fake `code` command (extensions, Node.js, winget, SEGGER, Config Tools, Installer, missing `code`), exit 0 and 31 and the output lines, the guards-13 gate (`phase.end 0` refused without the event, outcomes and warnings, older guards not blocked, script-only event, brief line), and the Step A0 wording of `phase_0.md` |
| `tests/test_docs_commands.py` | 3 | every `bm.py` and script command line shown in the phase files matches an existing command and its arguments |

Run with:

```text
python -W error::ResourceWarning -m unittest discover -s tests
```

---

## 9. Limits and future work

| Limit | Direction |
|---|---|
| Journal is advisory because the agent invokes it | Host-owned enforcement; this journal format is designed to be reusable there |
| Git as shared store: the pull request and promotion are manual, and `--reviewer` is free text | Branch protection and CODEOWNERS on `lessons/promoted/` (section 5.7); a service-hosted memory with the same lesson format if demand grows |
| Publishing is silent, so a scrubber miss reaches a remote branch before a person looks | The branch is review-only and is never merged unreviewed; keep `scrub_terms` current; reject the pull request and have an admin purge the branch if anything slipped through |
| Sub-skills do not read lessons | Let `layer-labeler`, `pin-clock-config`, and `cortex-m-debug` query memory directly |
| Lessons are prose | Promote recurring lessons (`validator_candidate`) into scripted checks |
| Single run per `./output/` | Multiple concurrent runs would need separate output roots |
