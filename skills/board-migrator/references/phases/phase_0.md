# Phase 0 - Preflight

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 0`).

Paths: `scripts/...` and `references/...` mean files in this skill's directory (the skill knows its
own scripts and references). Run a script by that location, for example `python scripts/bm.py env`,
and keep the working directory at the workspace root, because `./output` lives there. If you do
not know where the skill is, ask the host.

## Step 0 - launch notice gate (guards 11)

This is the first thing in every session, a resume too. Your first action is ONE question, asked
with the ask tool of the host (plain chat if it has none): the notice of `SKILL.md` Step 0 (the
text of `../disclaimer.md`), word for word, followed by `Continue or Stop?`, with exactly the
options Continue and Stop. Do not rephrase it or ask another question. No tool call, file read or
script runs before the answer. If the user chooses Stop (or anything that is not a yes), do
nothing further: write no files, create no journal, and say that you stopped. If they choose
Continue, go on with Step A0.

Once the journal exists (after `journal.py init`, or after `journal.py resume`) record the answer
with `python scripts/journal.py disclaimer --host <claude|copilot|other> --answer
"<their answer, verbatim>"`. The script writes the script-only event `disclaimer.shown` (outcome
`accepted` or `declined`, the answer, the hash of the text); it cannot be emitted by hand. At
guards 11 `phase.start` is refused until the latest answer is an accepted one, and a declined
answer exits 1 with a STOP line. `journal.py brief` prints `DISCLAIMER_ACCEPTED=yes|no`.

## Step A0 - install probe (guards 13)

Run this right after the launch notice and before anything else in Phase 0. It is a check; it
installs nothing.

1. Run `python scripts/bm.py probe`. It looks at what a script can see: the Python packages, the
   VS Code extensions `nxpsemiconductors.mcuxpresso` and `klievan.jlink-mcp`, Node.js, winget, the
   MCUXpresso Installer, SEGGER J-Link and the NXP Config Tools. Read its lines:
   `MISSING|item|why|installer guide section`, `AGENT_CHECK|tool|how` and `PROBE_RESULT=ok|missing`
   (exit 0, or 31 when something is missing).
2. Test every `AGENT_CHECK|` line yourself, because only you can see your tools: call
   `mcuxpresso_listToolchains` and `mcp__jlink__check_setup`. A tool that is not available is
   missing, even when its extension is installed (a reload of VS Code may be needed).
3. Nothing missing: go on with Step A. Something missing: you install nothing here. Show the user
   ONE list (the MISSING lines and the AGENT_CHECK tools that are not available) and tell them to
   run `/board-migrator-installer` (the installer skill: it needs no workspace folder, asks before
   it installs and checks each result), or to install the items themselves. Ask whether they want
   to stop and do that now (the next session starts at this step again and probes again) or
   continue without it. A tool the run cannot go without that stays missing ends Phase 0 as before
   (rule 1).
4. Record the result once the journal exists (right after `journal.py init`, like `config-resolved`):
   `python scripts/journal.py install-probe --outcome none_missing|installed|installed_reload|declined|not_windows`.
   `installed` means the user installed what was missing and the probe now passes;
   `installed_reload` means something was installed and a reload of VS Code is still pending;
   `declined` means the user chose to continue with something missing; `not_windows` means the probe
   found something missing on a system where the installer skill only reports.
   The script writes the script-only event `install.probe`. At guards 13 `phase.end 0` is refused
   without it; `installed_reload` and `declined` pass with a warning. `journal.py brief` prints
   `INSTALL_PROBE=`.

## Step A - find, or make, the migration config (guards 7)

Run this before the preflight below. `bm.py config` is the helper (`scripts/init_config.py`); it never
calls an MCP server and never writes anywhere except the config itself.

1. Find it: `python scripts/bm.py config find [--config <path>] [--project <source project>] --workspace <workspace root>`.
   Order: the path the user gave, then the project location, then the workspace root. Only the exact
   name `migration_config.json` counts and there is no recursive search. Read `CONFIG_STATUS=`:
   `complete` (use it as it is, but it still needs the sign-off of step 5a), `incomplete` or `invalid` (tell the user what `MISSING_REQUIRED=` /
   `INVALID_PATHS=` / `CONFIG_PROBLEM_n=` say and offer the update below; an invalid file is never
   repaired), `ambiguous` (two different files: ask which one, never merge), `none` (go to 2).
2. Ask the MCUXpresso MCP server (when it is available) and save the answers as JSON to
   `./output/.boardmig/mcp_detect.json`: `{"toolchains": <listToolchains>, "repositories":
   <listRepositories>, "providers": <listDebugProbes>}`. No server: Step A0 sent the user to the
   installer skill; when they continued without it, skip this and the draft uses PATH only.
3. Draft: `bm.py config draft --workspace <root> [--source-project <dir>] [--board <name>] --detected ./output/.boardmig/mcp_detect.json --out ./output/.boardmig/config_draft.json`.
   The output lists `ROW|field|value|provenance` (user, detected, derived or default), `ASK|` questions,
   `ALT|` alternatives, `OFFER|` installs and `NOTE|` lines. No value is invented: what cannot be
   found is a question.
4. Show the user the table and the questions. They MUST confirm or correct every row and fill every gap;
   always ask `project.target_is_evk` (and `inputs.target_board_config` when it is false) and whether
   extra hardware (`additional_hardware`: name, interface, connection, docs) is attached. The source
   project and the documentation folders are never written to. The config cannot be declined or
   skipped: it is written, then signed off in step 5a.
5. Write it in the workspace root: `bm.py config write --draft ./output/.boardmig/config_draft.json --dest <workspace root> [--set key=value ...] [--update]`.
   It checks the schema, the required inputs and that every path exists; it never overwrites (`--update`
   merges and keeps a `.bak`). Memory is written as `"memory": {"enabled": false}`.
5a. **CONFIG SIGN-OFF (STOP).** Show the user the config as it stands on disk: the table
   (field, value, provenance) of the written file, or, for a `complete` file that was found, a
   short summary of its inputs (source project, EVK SDK, documentation folders, target is
   EVK or not) and its path. Then STOP and ask ONE question with `AskUserQuestion` whose options
   are exactly `Accept as is`, `Change something` and `I'll modify it myself`. There is no option
   to decline or skip the config. If the user types their own answer instead, treat it as a
   change request (or answer their question) and ask again. Do nothing else in this turn: no
   `bm.py env`, no Step B, no `journal.py config-resolved`, no Phase 1 reading. This stop lasts only
   until the user answers: it covers the turn that asks the question and nothing after it. Once
   they approve, carry on with step 6, Step B and the preflight without asking anything else.
   - `Accept as is`: record the answer in step 6.
   - `Change something`: apply the change with `bm.py config write --update --set key=value`,
     show the new table and ask the same question again.
   - `I'll modify it myself`: print the path of the file and wait; do nothing until the user says
     they are done. Then run `bm.py config find` to check the file, show its summary and ask the
     same question again. Never edit the file for them in this case.
   Keep the user's answer word for word; it is recorded in step 6 (`Accept as is` approves).
6. Record it: `python scripts/journal.py config-resolved --outcome found|updated|generated --path <file> --answer "<the user's sign-off, verbatim>" [--draft <draft>]`,
   Run it after `journal.py init`. The script refuses a
   missing answer or one that does not start with an approving word (approve, accept, yes, ok,
   confirmed); it records the answer and the file hash. `phase.end 0` is refused when the
   config file changed after the sign-off (guards 10): show it again and record a new sign-off.
   A later resume also warns if the file changed.
6a. BOM and netlist files (guards 9). Optional config keys `inputs.source_netlist`, `inputs.source_bom`,
   `inputs.target_netlist` and `inputs.target_bom` name them; the draft also finds them by content in the
   single source or target documentation folder. When a folder holds only a schematic PDF and no BOM or
   netlist, tell the user plainly: "No BOM or netlist found. Export both from your CAD tool for reliable
   results. Continuing with the PDF, marked unreliable." Record it as a non-blocking assumption:
   `journal.py assumption --topic schematic_pdf_only --text "..." --basis "<folder>"`. Facts taken from
   that PDF go to the unverified list that the user confirms at the Phase 4 plan gate.
7. A missing Arm GNU toolchain or SEGGER install is an `OFFER|` line: ask, and only after the user agrees
   call `mcuxpresso_installToolchain` (`Arm GNU Toolchain`) or `mcuxpresso_installDependencies`
   (`Debug Support`); then list again and update the config. Never install without that answer.

## Step B - register the EVK SDK (MCUXpresso MCP)

After the config is confirmed: save `mcuxpresso_listRepositories` to `./output/.boardmig/mcp_repos.json`
and run `bm.py config sdk-check --config <config> --repos ./output/.boardmig/mcp_repos.json`.
Act on `SDK_ACTION=`:

| SDK_ACTION | What to do | `sdk-ready --outcome` |
|---|---|---|
| none | Registered already (`SDK_REGISTERED_AS=`) | already_registered |
| install_local_repo | `mcuxpresso_installLocalRepo` with `SDK_REPO_PATH=` | installed_local |
| install_local_archive | `mcuxpresso_installLocalArchive` with `SDK_ARCHIVE=` into the workspace root; update `inputs.evk_sdk` | installed_archive |
| offer_download | Ask first. Then `mcuxpresso_listRemoteStandalonePackages`, `mcuxpresso_installRemoteStandalonePackage` into the workspace root (`mcuxpresso_installRemoteRepo` is the fallback); update `inputs.evk_sdk` | installed_remote |
| ask | Several archives, or the folder is not an SDK: ask the user | (after the answer) |
| warn_no_mcp | No MCUXpresso server: do Step A0 first (the installer skill). Only when the user continued without it: continue and warn that Phase 5 may have to hand-author the build files | no_mcp |

Then confirm with `mcuxpresso_listRepositories` again (and `mcuxpresso_listSupportedBoards` when the
board is known) and record `python scripts/journal.py sdk-ready --outcome <outcome> --sdk <path> [--registered-as <path>]`.
If the user declines the download or the install, record `--outcome declined`. `phase.end 0` needs both
`config.resolved` and `sdk.ready`; `declined` and `no_mcp` pass with a warning. The install tools are for
the SDK, the toolchain and the debug support only; the BUILD stays a raw `cmake --build` (rule 11).

## Step C - a tool that is missing later (only with the user's yes)

When Step A (`OFFER|` lines), Step B or the Preflight finds, after Step A0, that a tool the run
needs is missing (the compiler, CMake, Ninja or Make, the Config Tools, the SEGGER software, the
Python packages, Node.js, the `jlink` extension, a `jlink` or `chipdocs` server the host does not
find), do not install it here: tell the user to run `/board-migrator-installer`, or to install it
themselves, and to start this skill again. The installer skill probes, shows one list, installs only
after their yes and checks each result. A tool the run cannot go without that stays missing ends
Phase 0 as before.

## Preflight

If the user supplied a `MIGRATION_CONFIG` JSON, or Step A wrote one, LOAD IT FIRST - it front-loads the
inputs, tool paths, and env vars, so the agent does not have to search for them and prompts only for
a REQUIRED field that is missing or invalid.

```bash
# With a config (it applies its tools.* paths and env.* vars, only if unset, BEFORE the checks
# and echoes the resolved input/tool/env values; a missing or partial config is fine):
python scripts/bm.py env --config <path to MIGRATION_CONFIG>
# Without a config:
python scripts/bm.py env
```

- If a `MIGRATION_CONFIG` was supplied, `bm.py env` (via `scripts/load_config.py`) parses it,
  PREPENDS each `tools.*` path to `PATH`, APPLIES each `env.*` var only if not already set, and
  echoes the resolved `SOURCE_PROJECT` / `EVK_SDK` / other input paths, `TOOL_*`, and
  `MISSING_REQUIRED` / `INVALID_PATHS`. Read those back and treat them as the inputs for the run
  (JSON-first). To run the loader on its own:
  `python scripts/load_config.py --config <path>`.
- `bm.py env` verifies Python 3.8+, ARM GCC (`arm-none-eabi-gcc`), CMake, and a generator
  (Ninja or Make). Non-zero exit (30) -> print the install hint and STOP.
- Confirm the required inputs (`SOURCE_PROJECT`, `EVK_SDK`) exist on disk (or that the source is
  an NL idea). Prompt (`AskUserQuestion`) ONLY for a REQUIRED input the config did not supply or
  that resolves to a nonexistent path (`MISSING_REQUIRED` / `INVALID_PATHS` from the loader);
  everything the config DID supply is taken as-is - do not re-ask for it. With NO config, gather
  all inputs interactively as usual. A missing OPTIONAL field (e.g. `source_config` /
  `target_board_config`) is NORMAL - never treat it as an error; use the documented fallbacks.
- Auto-detect the optional structured artifacts NOT already provided by the config: glob
  `SOURCE_PROJECT` for a `SOURCE_CONFIG` (`.ioc` / `*.dts*` / `sdkconfig` / `.mex` /
  `pins_arduino.h` / `.map`). Note which documentation folders were supplied (`SOURCE_DOCS`,
  `TARGET_DOCS`, and the optional `EVK_DESIGN`) so Phase 1 can index them.
  Determine `TARGET_IS_EVK` (from the config's `project.target_is_evk` if present, else by
  comparing the requested board name to the EVK board name in the SDK; ask only if genuinely
  ambiguous), and `DEMO_NAME` (from `project.demo_name` if present, else derive + announce).
- Env vars from the config are applied SESSION-ONLY. Because env vars do NOT persist between the
  agent's separate bash calls (CRITICAL RULE 10), re-run the config load (or inline the literal
  `env.*` / `tools.*` values you read back) at the top of each later bash block that needs them.
- OPTIONAL MCUXpresso MCP discovery (when the `mcuxpresso-tools` server is available): Step A already
  saved `mcuxpresso_listToolchains` (the exact ARM GCC path instead of PATH-guessing),
  `mcuxpresso_listRepositories` (the EVK SDK registration) and `mcuxpresso_listDebugProbes` (is a probe
  attached right now). The probe answer is a first look only: a missing probe here does NOT mean no
  flash and test later, because Phase 7 asks the user to connect the hardware and looks for the probe
  again (`phase_7.md`, Step 0 and step 3). These supplement `bm.py env`, they do not replace the
  toolchain preflight.
- Memory is OFF by default. Run `journal.py init ... --memory on` (then `memory.py sync` and
  `memory.py begin`) only when `load_config.py` printed `MEMORY_ENABLED=1`.
- `journal.py init` comes after the preflight passes; then record `config-resolved` and `sdk-ready`
  (Steps A and B) and end the phase.

## Then go straight on to Phase 1

Phase 0 asks the user only what this file names: the launch notice (Step 0), the config sign-off
(step 5a), a missing or invalid input, and an install or download offer (steps 7, B and C). Starting
Phase 1 is not one of them. When `phase.end 0` is accepted, do not ask whether to start Phase 1 and
do not summarize and wait. Run `journal.py gate-check --phase 1` and start `phases/phase_1.md` in
the same turn.
