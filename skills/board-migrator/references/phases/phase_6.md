# Phase 6 - Pin/clock config (local generator) -> delegate to `pin-clock-config`

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 6`).

DELEGATE this phase: activate the `pin-clock-config` skill, which owns the pin-selection rules
(`references/pin_info_prompt.md`, the three-layer SoC/EVK/board model) and the local generate loop. It derives
a validated `pin_info` from the manifest + target-layer authority, writes it to `pin_info.json`,
runs its bundled `scripts/gen_config.py` (which validates pin_info against the device data, checks
that each IP is really on its pin, asks the locally installed NXP Config Tools to create a new
configuration for the part and board, injects the pins into it, and runs the tools headless with a
timeout; the bundled 25.09 `.mex` template is only a warned fallback, so read the `warnings` of
the result and log them), drops the 4 files (pin_mux +
clock_config) over the new project's board directory, and verifies semantically with
`pin_check.py` (every requested pin present with the right peripheral, nothing unexpected, manifest
pins covered). Pass the configured Config Tools folder as `--tools-path "$TOOL_CONFIG_TOOLS_PATH"`
when `tools.config_tools_path` is set; otherwise the newest installed version is used and the
result names it (`config_tools.version`).

The board files of the target (`board.c`, `pin_mux.c`, `clock_config.c`) and the device folder are
listed by `bm.py inputs sdk board <board id>` when the SDK index exists (Phase 1 step 0b).

When the manifest has structured clock targets (`board_map.clock_map[*].target` / `.config`, see
Phase 4), pass `--manifest ./output/migration_manifest.json`: `clock_check.py` then compares the
boot clock configuration that `BOARD_InitBootClocks()` calls with those targets (output
frequencies, expected configuration name, and the `BOARD_BOOTCLOCK<NAME>_CORE_CLOCK` define when a
target is marked `core`). A miss fails the run with stage `clock_check` and lists every
configuration in the file with its frequencies, so pick another board or configuration or correct
the target. The check trusts the values the Config Tools computed; it does not recompute PLL
arithmetic and cannot catch a wrong crystal value. The Phase 6 `phase.end` gate runs the same check
on the project's `clock_config.c` when targets exist (and does nothing when they do not).

With guards 9 the Phase 6 start gate refuses to run while the unverified facts list is stale or was
not confirmed at the plan gate. Do not take a custom-board pin from a fact that is still
unverified (a pin read only from a schematic PDF): ask the user to confirm it, or take the pin from
the netlist. See `bm.py inputs unverified --check`.

Pass it `soc_part_number`, `board_name`, `TARGET_IS_EVK`, and the manifest path. It handles the
`ok:false` retry (3-round cap) and the downgrade-to-reference-example fallback. When it returns
with the 4 files in place, continue to Phase 7. Phase 7 starts by asking the user to connect the
board and the debug probe (`phase_7.md`, Step 0), so do not ask for that here and do not decide
from the probe list of Phase 0 whether there will be a flash.
