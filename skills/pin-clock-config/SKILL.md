---
name: pin-clock-config
description: Generate NXP pin-mux + clock configuration (pin_mux.c/.h + clock_config.c/.h) for a target board/SoC by running the skill's bundled local generator (scripts/gen_config.py) against a locally installed NXP Config Tools. Derives a validated pin_info array from a migration manifest and structured artifacts (source config, target board config, or the target documentation set), models pins across three layers - SoC legality, EVK proven template, and the custom board authority - and drives the local generate loop (validate, generate, drop the 4 files) with an ok:false retry + downgrade-to-reference-example fallback. No MCP server to launch. Invoked standalone to produce pin/clock config for a board, or by the board-migrator orchestrator as its Phase 6 step.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Any OS with Python 3.8+ and NXP Config Tools installed locally. The bundled engine auto-detects the newest Config Tools under C:\NXP\MCUX_CFG_* (Windows) or /opt/nxp/MCUX_CFG_* (Linux); override with --tools-path, MCUX_CONFIG_TOOLS_PATH or --tools-version. No MCP server required. The tool creates the starting configuration and supplies the pin data (it may download data on first use); the pin DB, board list and .mex templates under scripts/data/ are the offline fallback.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read Write Glob Grep AskUserQuestion
---

# Pin/Clock Config Generator (local generator)

Generate the 4 pin/clock files (pin_mux.c/.h + clock_config.c/.h) for a target board/SoC. This is
the board-migrator Phase 6 step, usable on its own. Pin selection is artifact-driven; the bundled
local generator (`scripts/gen_config.py`) performs the deterministic generation by running your
locally installed NXP Config Tools. There is NO MCP server to launch.

Follow `references/pin_info_prompt.md` for the full pin-selection rules, the three-layer
model (SoC legality / EVK template / custom-board authority), the output format, and the
validation checklist.

Paths: `scripts/...` and `references/...` (and files next to this `SKILL.md`) mean files in this
skill's directory; the skill knows its own scripts. Run a script by that location, for example
`python scripts/gen_config.py ...`, and keep the working directory at the workspace root, because `./output`
lives there. If you do not know where the skill is, ask the host.

## Prerequisites

- Python 3.8+ on PATH.
- NXP Config Tools installed locally. Lookup order (first rule that applies decides; an explicit
  request never falls back to a different install):
  1. `--tools-path DIR` - DIR is the folder that contains `bin/`. The orchestrator passes the
     migration config value `tools.config_tools_path` (exported by `load_config.py` as
     `TOOL_CONFIG_TOOLS_PATH`) this way: `--tools-path "$TOOL_CONFIG_TOOLS_PATH"` when it is set.
  2. env `MCUX_CONFIG_TOOLS_PATH` (same meaning).
  3. A scan of `C:\NXP`, `C:\Program Files\NXP`, `C:\Program Files (x86)\NXP` (Windows) or
     `/opt/nxp`, `~/nxp`, `/usr/local/nxp` (Linux) for `MCUX_CFG_<ver>` folders. With
     `--tools-version VER` (or env `MCUX_CONFIG_TOOLS_VERSION`) exactly that version is used and an
     error lists the installed ones; otherwise the NEWEST installed version is used.
  The success JSON reports `config_tools` (version, executable, how it was chosen) so a run states
  which tool produced the files.
- Device data. The installed tool keeps its data in `C:\ProgramData\NXP\mcu_data_<tool version>\`
  (set env `MCUX_CONFIG_MCU_DATA_DIR` to name another folder; on Linux this is not auto-detected).
  The engine takes pin names, packages and signals from there and asks the tool to create the
  starting configuration (`-MCU <mcu> -SDKversion ksdk2_0 -Board <board> -PartNum <part>
  -ExportMEX`), so the result matches the installed tool release. A first run for an MCU may
  download its data (about 10 s extra, needs network). Without that data the bundled files under
  `scripts/data/` (SoC pin DB, board list, 25.09 `.mex` templates) are used and
  the result carries a warning saying so (`PIN_DATA_BUNDLED`, `TEMPLATE_FALLBACK`).

## Inputs

- `soc_part_number` and `board_name` for the target.
- `TARGET_IS_EVK` - decides whether the EVK layer is the new-board authority or a suggestion.
- Pin sources: the migration manifest (`migration_manifest.json`) + target-layer authority (EVK
  SDK board files / closest example `pin_mux.c` when `TARGET_IS_EVK`, else the custom board's
  `TARGET_BOARD_CONFIG` or its `TARGET_DOCS` netlist/pinout), validated against the SoC pin DB.
- The new project's board directory (where the 4 files are dropped).
- `DEMO_NAME` - names the working dir. The orchestrator passes one; when run standalone, derive it
  from `board_name`/`soc_part_number` and CREATE `./output/` (`mkdir -p`) before
  writing any artifact - do not assume it already exists. The generated pin/clock files drop over
  the project's board directory under `./output/${DEMO_NAME}/`; the `pin_info.json` artifact sits
  in `./output/`.


## Rules

- Claude does reasoning + file ops; the local generator does deterministic pin/clock generation. It
  validates only pin_info FORMAT/COMPLIANCE, not whether the pins are electrically correct.
- Never fabricate pin data. Every pin traces to an artifact (see `references/pin_info_prompt.md`).
- Build `pin_info` as valid JSON and WRITE IT TO A FILE (`pin_info.json`) - the generator reads it
  from disk, so there is no argument-length/truncation limit. Validate the JSON before invoking.
- End every step in exactly ONE tool call. Never emit an analysis-only turn with no tool call - a
  tool-less turn stalls the run with the runtime's "failure in the model's thought process" error;
  reason briefly, then IMMEDIATELY act.

## Procedure

1. Derive `pin_info` from the manifest + structured artifacts using `references/pin_info_prompt.md`. EVERY
   pin is validated against the SoC legality layer. Write the array to `pin_info.json` in the
   working dir.
2. Run the bundled generator, pointing `--out-dir` at the new project's board directory. It
   validates pin_info against the pin data (pin exists, IP is on that pin), asks the installed
   Config Tools to create a new configuration for the part and board, puts the requested pins into
   it, runs the tool headless (with a timeout), checks that the tool really honored every
   requested pin, and copies the 4 generated files into `--out-dir` (multi-core parts: the
   configuration's selected core; the other cores are listed as `other_cores`). It prints a JSON
   result (`ok`, `config_files`, `core`, `other_cores`, `pin_check`, `config_tools`,
   `configuration`, `pin_data`, `warnings`, `errors`) to stdout and exits non-zero on failure.
   `configuration` says how the starting point was made (`new_configuration` or
   `bundled_template`), its package, board and clock configuration names; `pin_data` says whether
   the pin names came from the installed tool or the bundled files. Add `--no-new-configuration`
   to use the bundled template on purpose (offline, or to reproduce an old run):

   ```bash
   python scripts/gen_config.py \
     --soc "$SOC_PART_NUMBER" \
     --board "$BOARD_NAME" \
     --pin-info pin_info.json \
     --out-dir "$BOARD_DIR" \
     --manifest migration_manifest.json
   ```

   `--manifest` is optional. When the manifest's `board_map.clock_map` entries carry structured
   `target` / `config` fields, the generator also compares the boot clock configuration that
   `BOARD_InitBootClocks()` calls in the generated `clock_config.c` with them (`clock_check` in the
   result; stage `clock_check` on a miss). Without such fields it adds the warning
   `CLOCK_NO_TARGETS` and checks nothing.

3. Verify the config semantically against the manifest (correct pins, correct signals, no
   conflicts). The mechanical part is a script; run it on the generated `pin_mux.c`:

   ```bash
   python scripts/pin_check.py \
     --pin-info pin_info.json --pin-mux "$BOARD_DIR/pin_mux.c" \
     --manifest migration_manifest.json
   ```

   It prints `RESULT=pass|fail` (exit 0 / 1 / 2 for usage errors). `ERROR[...]` lines (requested
   pin missing, wrong peripheral, manifest pin not requested) must be fixed; `WARN[...]` lines
   (pin in the output that was not requested, pin not in the manifest) must be reviewed.

   The clocks have their own script, which can also be run on its own on any folder holding
   `clock_config.c` (and `clock_config.h`):

   ```bash
   python scripts/clock_check.py \
     --config-dir "$BOARD_DIR" --manifest migration_manifest.json
   ```

   It finds the configuration `BOARD_InitBootClocks()` calls, reads that configuration's YAML
   `outputs` block (the frequencies the Config Tools computed) and compares them with the
   manifest targets. Same output format (`RESULT=pass|fail`, `ERROR[...]`, `WARN[...]`). It proves
   the file claims the requested frequencies; it does not recompute PLL arithmetic and cannot
   catch a wrong crystal value entered in the tool (that needs a runtime check on the board).

4. **Runtime clock check (optional, when a debug probe is attached).** After the firmware has run
   `BOARD_InitBootClocks()` the variable `SystemCoreClock` holds the core frequency the clock code
   set. `clock_runtime.py` closes the loop on the board; the probe work is done by
   `mcu-runtime-debug` (section 3b there), the comparison by this script:

   ```bash
   python scripts/clock_runtime.py addr --elf <built .elf>
   # read 4 bytes at SYMBOL_ADDR with the jlink MCP read_memory, core halted after the boot code
   python scripts/clock_runtime.py compare --manifest migration_manifest.json \
     --hex "80 D1 F0 08" --elf <built .elf> --out ./output
   ```

   It compares with the manifest clock target that has `core:true` and prints `RUNTIME_CORE_HZ=`,
   `WANTED_HZ=` and `RESULT=pass|fail|skip` (`skip` + `CLOCK_RUNTIME_NO_CORE_TARGET` when no target
   is marked). Run it once after the clock milestone passes its build; it is advisory, not a gate.
   A `fail` (`CLOCK_RUNTIME_MISMATCH`) is a finding to fix in the clock layer, never in the
   application. A pass proves the firmware ended up with the planned core clock; it does not measure
   the crystal, so a wrong crystal value is still not seen. The result is journaled as
   `clock.runtime` when a board-migrator journal exists.

## Failure handling

- `ok:false` (non-zero exit): read the JSON `stage` and `errors` on stdout, fix `pin_info.json` and
  re-run (max 3 rounds). No progress -> DOWNGRADE to the reference example's own pin_mux/clock_config
  (a REAL shipped file, NOT fabrication) and note it. Terminate only if even the reference does not
  cover the primary peripheral. Error codes by stage:
  - `pin_validation`: `PIN_NOT_FOUND` / `IP_NOT_IN_DEVICE` (use the device's own pin spelling, the
    error gives a suggestion such as `P1_8` vs `PIO1_8`), `PIN_NAME_FORMAT` warning when no device
    data exists.
  - `request_match`: `PIN_NOT_FOUND` / `IP_NOT_ON_PIN` - the IP exists but not on that pin; the
    message lists the peripherals the pin can carry. Name the exact instance (e.g. `LP_FLEXCOMM4`).
  - `generation` / `pin_check`: Config Tools failed or silently dropped a request
    (`REQUESTED_PIN_MISSING`, `WRONG_PERIPHERAL`); this is a real failure, not a warning.
  - `clock_check`: the generated boot clock configuration does not meet the manifest targets. The
    message lists every configuration in the file with the frequencies of the target ids. Codes:
    `CLOCK_FREQ_MISMATCH` (outside the tolerance; says which other configuration reaches it, if
    any), `CLOCK_TARGET_MISSING` (that output id is not in the configuration; the message lists the
    ids it has), `CLOCK_BOOT_CONFIG_MISMATCH` (another configuration boots), `CLOCK_HEADER_MISMATCH`
    (`BOARD_BOOTCLOCK<NAME>_CORE_CLOCK` in `clock_config.h` differs), `CLOCK_TARGET_INVALID` (the
    manifest entry itself is malformed), `CLOCK_INIT_NOT_FOUND` / `CLOCK_INIT_AMBIGUOUS` /
    `CLOCK_YAML_UNPARSEABLE` (the file does not have the Config Tools layout, for example a
    hand-edited file; never treated as a pass). Fix the target in the manifest (and re-approve the
    plan if it changed), or pick another board / clock configuration; do not edit `clock_config.c`
    to satisfy the check.
- Read every entry of `warnings` in a successful result and put it in the migration log. They
  mean the files may not be what the installed tool would create:
  - `TEMPLATE_FALLBACK` / `TEMPLATE_VERSION_MISMATCH`: the tool could not create a configuration
    (the reasons are in the message) so the 25.09 bundled template was used; the clock
    configurations and tool profile are older than the installed tool.
  - `BOARD_SUBSTITUTED` / `BOARD_NOT_USED`: the tool does not know the requested board. An EVK with
    the same MCU (or no board at all) was used, so the clock configurations are not the custom
    board's; review `clock_config.c` against the manifest clock plan.
  - `PIN_DATA_BUNDLED`: pin names came from the bundled files, not from the installed tool.
  - `PACKAGE_MISMATCH`: the configuration package differs from the pin data part; `pin_num`
    values may be wrong.
  - `DATA_VERSION_MISMATCH`: the created configuration carries another data release than the
    running tool.
- `CONFIG_TOOLS_NOT_FOUND` (stage `config_tools`): the Config Tools binary is missing, or the
  requested path/version does not exist (the error lists installed versions). Pass `--tools-path` /
  `--tools-version` or set the env vars and re-run; this environment fix does NOT consume the
  semantic 3-round cap.
- Generated config wrong after verify: fix pin_info and re-generate on an independent 3-round
  budget; then downgrade.
