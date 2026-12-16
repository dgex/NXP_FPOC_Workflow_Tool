# Phase 5 - Create a NEW standalone FREESTANDING project at `./output/${DEMO_NAME}/`

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 5`).

The deliverable project is created at `./output/${DEMO_NAME}/` - NOT inside the EVK SDK tree, and
NOT nested under a `project/` subfolder (`${DEMO_NAME}` IS the project dir). It is a FREESTANDING
project that references the EVK SDK out-of-tree via an absolute `SdkRootDirPath`; the SDK stays
READ-ONLY. `mkdir -p ./output/` first if needed. The migration artifacts (plan, manifest, logs,
etc.) sit in `./output/` alongside - NOT inside - the project directory.

Read `./output/effective_guidelines.md` before you write or edit any file in this phase (CRITICAL
RULE 19). The build itself is not part of the guideline: the project is built with the MCUXpresso
build system (CMake presets, Ninja, the SDK `armgcc` toolchain file) that the scaffold below sets up.

PREFERRED (MCUXpresso MCP) - scaffold the project so its CMake / Kconfig / example.yml / preset /
`mcux_include.json` wiring is correct by construction:

1. Validate the target with `mcuxpresso_listSupportedBoards` (confirm the board ID) and
   `mcuxpresso_listSupportedExamples` (find the SDK example CLOSEST to the target peripherals, e.g.
   `hello_world` or a peripheral example that already wires up the buses you need). With the SDK
   index (guards 9, Phase 1 step 0b) first narrow it down:
   `bm.py inputs sdk example --board <id> --find "<peripheral words>"` lists the closest examples
   with their board files; confirm the pick with `mcuxpresso_listSupportedExamples`.
2. Scaffold it at `./output/${DEMO_NAME}/`:
   - `mcuxpresso_importExampleFromRepo` with `appType: "Freestanding"` and `exampleLocation` set to
     `./output/${DEMO_NAME}/` - import that closest example as the structural baseline (the
     usual choice), OR
   - `mcuxpresso_createProject` with `destinationPath` set to `./output/${DEMO_NAME}/` - an
     NPW-style bare project when no example is close.

   Confirm the result with `mcuxpresso_listProjectsFromWorkspace`.
3. Now REPLACE the scaffold's demo behavior with your own (CRITICAL RULE 3): the imported example is
   STRUCTURAL REFERENCE ONLY - keep its build wiring, discard its magic numbers / baud rates /
   peripheral-instance choices / comments. Rename/retarget as needed for `${DEMO_NAME}` and the new
   board/core (`board`, `core_id`). Lay the project out like the SOURCE project, using the
   approved `path_map` (CRITICAL RULE 21): the example's folders stay only where the build needs a
   fixed place (startup, linker script, `board/`, `drivers/`, CMake presets).
4. Snapshot a baseline (git init or a file-list snapshot of the pristine scaffold) so later phases
   can diff what changed.

FALLBACK (MCP unavailable) - author the freestanding project from scratch:

1. Locate the SDK's `demo_apps/hello_world` (and any example closest to the target peripherals)
   INSIDE `EVK_SDK` (with the SDK index, `bm.py inputs sdk example --path
   examples/demo_apps/hello_world --board <id>` gives the paths). Read its `CMakeLists.txt`,
   `Kconfig`, `example.yml`, `CMakePresets.json`,
   `mcux_include.json`, board config, startup, and linker files to learn the SDK's conventions.
   Treat these as REFERENCE ONLY (read-only).
2. Create the project at `./output/${DEMO_NAME}/`. Author from scratch, following the SDK
   conventions:

   - A main source file `${DEMO_NAME}.c` (plus any additional app/glue sources).
   - `CMakeLists.txt`, `Kconfig`, `example.yml`, `CMakePresets.json`, `mcux_include.json`
     adapted to the new project and targeting the new board/core (`board`, `core_id`). Set an
     ABSOLUTE `SdkRootDirPath` pointing at `EVK_SDK` so the out-of-tree project resolves the SDK's
     drivers/CMake includes (this is what makes a freestanding project build outside the SDK tree).
   - `readme.md` stub (filled in Phase 8).
   Do NOT copy the reference example's demo behavior - only its structural wiring.
3. Snapshot a baseline (git init or a file-list snapshot of the pristine new project) so later
   phases can diff what changed.
