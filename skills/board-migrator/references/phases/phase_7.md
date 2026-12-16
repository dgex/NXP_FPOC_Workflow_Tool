# Phase 7 - Integrate + build + flash/verify (INCREMENTAL LOOP, LOWER LAYERS ONLY)

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 7`).

Phase 7 is a LOOP where integration, build, AND flash/runtime-verify all happen, ONE MILESTONE AT
A TIME (build and flash are STEPS INSIDE the loop, run once per milestone). Do NOT integrate
everything and build/flash once at the end - that anti-pattern destroys fault localization. A
MILESTONE is a coherent, independently-verifiable increment (typically one peripheral / bring-up
tier), small enough that a failure points at the delta you just added.

**Guidelines.** Read `./output/effective_guidelines.md` at the start of Phase 7 and again before
each milestone that authors or edits a file (CRITICAL RULE 19). The layer-map action of each file
decides the style: `adapt` files keep their own style with minimal changes, `author` files follow the
SDK style (the SDK `.clang-format` when the EVK SDK has one), `preserve` files are never touched.
Write every deviation from the guidelines to `./output/deviations.md` as the guideline describes.

**Milestone log.** At the START of Phase 7, create `./output/migration_log.md` (a

free-form Markdown record, distinct from `migration_plan.md`): a header naming the project +
a pointer to `migration_manifest.json` / `migration_plan.md`, then ONE entry per milestone (step
6). It is the ADDITIVE plan-vs-actual history the Phase 8 README draws from; writing to it never
re-triggers the Phase 4 gate.

**Step 0 - connect the hardware (ASK before the first milestone).** The probe seen in Phase 0 was
only a first look: the user may plug the board in later, or may not have done it yet. Run
`J gate-check --phase 7` and `J emit phase.start`, then, BEFORE you integrate anything, ask ONE
question with `AskUserQuestion`: "Phase 7 builds and flashes the board one milestone at a time.
Connect the board and its debug probe to this computer now (USB, power, any shield), then answer
`Ready`, or choose `Skip hardware testing` to run build-only." The options are exactly `Ready` and
`Skip hardware testing`. On `Ready`, look for the probe now: `mcuxpresso_listDebugProbes`, or
`list_devices` of the `jlink` MCP server. If a probe is found, say which one and go on. If none is
found, say so, name the usual causes (cable, power, another debugger holding the probe) and ask once
more with the options `Retry` and `Skip hardware testing`. Record the outcome:
`J decision --topic hardware_connected --question "<the question>" --answer "<verbatim>"` when a
probe was seen, or `J decision --topic hardware_skip --question "<the question>" --answer
"<verbatim>"` on a skip. A skip means build-only for the milestones and a runtime check that is
deferred, never a silent default. Do not start the first milestone before this question is answered.

**The checkpoint loop.** Work through the milestones in board bring-up order (below). For EACH
milestone:

1. **Integrate the milestone (lower layers only), at FULL FIDELITY.** Note which
   `feature_inventory` id(s) this milestone delivers (record them in the milestone's
   `milestones` back-reference). Carry in preserved APPLICATION files with
   `python scripts/carry_in.py copy --all` (or `--files ...` for this milestone): a whole-file byte
   copy that goes where the manifest `path_map` says (`kept` = the same relative path, `moved` = its
   target; `--map SRC=DST` or `--dest-subdir` override it; CRITICAL RULE 21); NEVER
   read a preserved file and re-create it with a write tool. `carry_in.py plan` lists what is
   pending, `verify` re-hashes what was carried. Author the
   HAL/DRIVER, BSP/BOARD, and PORT-GLUE for THIS milestone against SDK `fsl_*` APIs and the
   generated pin/clock config; put each new file where the `path_map` plans it (the target of its
   `replaced` entry) and name it after the file it replaces; register any new sources in
   `CMakeLists.txt` (and Kconfig / example.yml as needed). Read the relevant `fsl_*.h` in the EVK SDK before calling any driver
   API, and source every hardware fact from the documentation set or the `chipdocs` MCP server -
   never invent it. Implement each feature to its FULL `acceptance` scope (CRITICAL RULE 16): NO
   stubs, placeholders, `TODO`s, no-ops, or hard-coded fake data standing in for real logic. If a
   feature turns out not to be portable as planned, do NOT quietly shrink it - STOP and route it
   through the capability-gap gate (`AskUserQuestion` -> user-approved resolution -> flip to
   `capability_gap` + re-emit the plan). NEVER edit a file the layer map marked
   APPLICATION-preserve; if you think you must, STOP and confirm, then record
   `journal.py decision --topic app_edit:<source-path>` (leaky abstraction -> shim
   decision).
2. **Build + VERIFY (REQUIRED to pass) via the standardized build command.** Run the bundled
   `scripts/bm.py build` (the same command on every OS), which `cd`s INTO the project
   directory (so all CMake/Ninja output stays under it, never in the terminal's cwd), reads
   `ARMGCC_DIR` / `SdkRootDirPath` / the MCUX venv from the project's `mcux_include.json` and
   applies them, runs RAW `cmake --preset` + `cmake --build --preset` (full compiler diagnostics
   visible - NOT `mcuxpresso_buildProject`, per CRITICAL RULE 11), tees the log to the config's own
   build dir (`<project>/<config>/build.log`), and VERIFIES a `.elf`/`.bin` was produced:

   ```bash
   python scripts/bm.py build ./output/${DEMO_NAME} debug
   # PowerShell: python scripts\bm.py build .\output\$DEMO_NAME debug
   ```

   Add `--migration-config <file>` to apply the `tools.*` / `env.*` values of the migration config
   to this one call. To run any other bundled script with the config applied, use
   `python scripts/bm.py run --config <file> <skill> <script> [args]`.

   It prints `BUILD_RESULT=pass|fail`, `BUILD_ARTIFACT=<.elf/.bin>` (on pass), `BUILD_LOG=...`,
   `BUILD_DIR=...` and, when the build wrote one, `BUILD_COMPILE_COMMANDS=...`, and exits non-zero
   on failure (exit 1 = build failed, 2 = could not start). The build MUST pass (BUILD_RESULT=pass) before you advance. Fix
   real build errors in the HAL / BSP / PORT-GLUE / build-config layers ONLY (never the preserved
   application) - read the diagnostics from stdout or `build.log`. Retry up to 5 times; a timeout is
   not a failure (re-run with a larger budget / in the background - do NOT clean between re-runs).
   If a failure is systemic, stop and report the cause honestly. (If `bm.py` is unavailable, fall
   back to raw `cmake --preset <config>` + `cmake --build --preset <config>` run FROM INSIDE
   `./output/${DEMO_NAME}/`, with the same env applied.)

3. **Flash + runtime-verify (BEST EFFORT) -> delegate to `mcu-runtime-debug`.** FIRST look for the
   probe again, every milestone: `mcuxpresso_listDebugProbes` or `list_devices` of the `jlink` MCP
   server. Do not reuse the answer of Phase 0 or of the last milestone, because a probe can be
   plugged in or removed between milestones. Only a probe that is not there NOW and a recorded
   `hardware_skip` decision (Step 0) skip the flash. If the user chose to skip earlier but a probe
   is attached now, say so and ask once whether to flash this milestone. If no probe is found and
   the user did not skip, ask them to connect it (the Step 0 question again) before you fall back
   to build-only. When a probe is available, DELEGATE to the `mcu-runtime-debug` skill for THIS
   increment: it owns the
   flash + fault-triage loop via the `jlink` MCP server (SEGGER J-Link), reads
   `<builddir>/runners.yaml` for the device / `.elf` / runners (nothing hardcoded), sets up the
   GDB server + RTT session, captures the debug-console log over BOTH the UART/VCOM serial port
   (the auto-discovered debug-probe COM port, where most SDK examples route `PRINTF`) and RTT,
   flashes the image, sets breakpoints on `main`/`HardFault_Handler`/`DefaultISR`, watches for a
   fault or a stuck `DefaultISR`, and confirms the unit behaves (its init returns success and the
   console/RTT shows the expected line), triaging with `diagnose_crash` / `snapshot` /
   `gdb_backtrace` / `rtt_read` plus the serial log and saving captures under
   `./output/debug/`. FAULT DECODE/CLASSIFICATION is delegated one level deeper: inside its triage
   step `mcu-runtime-debug` hands the captured fault registers (CFSR/HFSR/BFAR/MMFAR + stacked
   PC/LR) to the `cortex-m-debug` skill for the bit-by-bit decode and bug-class -> root cause, then
   maps that decoded cause to a lower-layer file. The orchestrator does NOT call `cortex-m-debug`
   directly; it flows through `mcu-runtime-debug`. If there is no probe after the check above (and
   the user was asked), note it in the milestone entry and proceed on a clean build, deferring the
   runtime verification to the next milestone that has a probe, or to the final checkpoint.

   Two things this delegation adds, both kept on disk and visible in `journal.py brief --phase 7`:
   the DEBUG BUDGET (`mcu-runtime-debug/scripts/debug_budget.py`: 5 iterations, 15 minutes, two
   identical failures in a row; the limits can be changed in the `debug` block of the migration
   config, which `load_config.py` reports as `DEBUG_MAX_MINUTES` and `DEBUG_MAX_ITERATIONS`) is
   state, not memory. EACH MILESTONE HAS ITS OWN BUDGET: at the start of the flash step run
   `debug_budget.py start --milestone <name>` (add `--max-minutes` and `--max-iterations` when the
   config sets them) and pass the same `--milestone <name>` to every later call. The clock starts
   at the FIRST FLASH (`debug_budget.py flash --milestone <name>` right before each flash), not at
   `start`, so the build and the reading of the sources are not counted, and the stop of an earlier
   milestone does not carry over. If the brief shows `DEBUG_BUDGET=stop` for the open milestone, do
   not flash again, report the diagnosis and ask the user (`DEBUG_BUDGET=not_started` means this
   milestone has not flashed yet); and, after the clock milestone, the
   optional RUNTIME CLOCK CHECK (`pin-clock-config/scripts/clock_runtime.py`, read through
   `SystemCoreClock`) whose `CLOCK_RUNTIME=` line shows the last result. A runtime clock `fail` is a
   finding to fix in the clock layer and to mention at the sign-off; it is advisory, never a gate.
4. **Feature-fidelity check, THEN milestone sign-off (ALWAYS stop) -> `AskUserQuestion`.** BEFORE
   presenting, verify every `feature_inventory` id this milestone claims is delivered at FULL scope:
   the code implements the behavior to its `acceptance` criteria, and run the stub scan on the
   milestone's authored and edited files: `python scripts/stub_scan.py --files <those files>`. It
   skips preserved, generated and build files, prints `STUB_BLOCKING` and a `RESULT`, writes
   `./output/stub_scan.md` and journals a script-only `stub.scan` event. A blocking finding (a
   `TODO`, `FIXME`, `XXX`, `HACK`, `not implemented`, `stub` or `placeholder` marker, an empty
   function body, or a non-void function that only returns a constant) means the milestone
   is NOT done (CRITICAL RULE 16). The scan is a pattern check: you still judge whether each
   feature meets its `acceptance` criteria. A hook that is empty on purpose carries
   `/* boardmig: allow-empty reason="..." */`; list every allowed hook from the report at the
   sign-off. A marker or a constant return has no waiver: finish the feature, or route it through the capability-gap gate -
   do NOT sign off around it. Then run the other two checks on the SAME build, in this order:

   ```bash
   python scripts/warning_gate.py --out ./output --project ./output/${DEMO_NAME}
   python scripts/check_registration.py --out ./output --project ./output/${DEMO_NAME}
   ```

   `warning_gate.py` reads the log of the last build (`BUILD_LOG`) and blocks on every compiler
   warning in a file this migration authored, replaced, or adapted on a changed line. Warnings in
   preserved files, generated files and the SDK are listed for information only, and a warning in a
   line you did not change in an adapted file is reported as inherited. It never changes compiler
   flags; the report names the flags the build used. A blocking warning is fixed in the code, or
   waived by an approved deviation (below). `check_registration.py` blocks on every authored source
   file (.c, .cpp, .s) that the build does not compile: it reads `compile_commands.json` from the
   build folder, and falls back to a text search of the CMake files when there is none. A file that
   is meant to stay out of the build carries `/* boardmig: not-built reason="..." */` in its first
   40 lines. All three checks work on the project tree as it is now: after ANY edit, build again and
   run the three checks again. Only once the milestone builds cleanly AND (probe present) passes its
   runtime check - OR builds cleanly with no probe attached - AND its features pass this fidelity
   check, PRESENT a short milestone summary (features delivered + their acceptance evidence, what
   was integrated, the build result, the runtime/console evidence, the deviations from the
   guidelines added in this milestone with their rationale and risk, and what the next milestone
   will be) and STOP for the user's go/no-go before doing anything else. For each new deviation ask
   for approval: `python scripts/deviations.py --out ./output list` prints each record with a
   12-character hash, and the answer is recorded with `J decision --topic "deviation:<id>"
   --question "record <hash>" --answer "<verbatim>"`. The answer must be an approval (for example
   "approved") and must quote the hash of the record as it is now; an edited record needs a new
   approval. A deviation the user does not approve must be removed from the code first. This
   gives the user time to test
   the increment on their own hardware and catch issues first. ALWAYS stop for this, even on a
   build-only milestone with no probe. Offer the
   user concrete options, e.g.: "continue to the next milestone", "there is an issue to address
   first", and an opt-out - "proceed through the remaining milestones without asking again". If
   the user reports an issue, stay on the CURRENT milestone, fix at the LOWEST failing tier, and
   RE-PRESENT; do not skip ahead. If the user opts out, suspend this sign-off for the rest of the
   run (the build-must-pass and runtime rules in step 5 still apply). The opt-out covers the
   feature milestones only, never the final `end_to_end` milestone (below). Only explicit
   confirmation (or a recorded opt-out) unlocks the next feature milestone.
5. **Advance only when clean AND signed off.** Do not integrate the next milestone until the
   current milestone builds cleanly AND (probe present) passes its runtime check AND the user has
   signed off (or opted out). On a build or runtime failure, fix at the LOWEST failing tier (lower
   layers only) and RE-CHECKPOINT the same milestone before continuing. Runtime fixes obey the
   SAME layer boundary as build fixes: only touch HAL/DRIVER, BSP/BOARD, PORT-GLUE, or
   BUILD/CONFIG. A crash inside preserved APPLICATION code almost always traces to a lower-layer
   defect (wrong pin/clock/param, glue) - fix it there. If a fault can only be resolved by editing
   preserved APPLICATION code, STOP and confirm (leaky abstraction -> shim decision).
6. **Log the milestone (append to `migration_log.md`).** Before advancing, append ONE entry for
   the milestone to `./output/migration_log.md` capturing: the milestone name +

   bring-up tier + order index (and timestamp); the `feature_inventory` id(s) this milestone
   delivered and their status (`implemented` at full scope / `deferred(reason)` only if gap-approved);
   the files authored/edited grouped BY LAYER (HAL/DRIVER / BSP/BOARD / PORT-GLUE / BUILD/CONFIG) plus
   which APPLICATION files were carried in verbatim; the build result (pass; retry count if any); the
   runtime/console evidence (probe present: the RTT/serial line seen + fault-triage result; or "no
   probe - build-only, runtime deferred"); the sign-off outcome (confirmed / issue-fixed-and-
   re-presented / opted-out); and what the next milestone will be. This is additive history - it does
   NOT re-trigger the Phase 4 gate. Start each entry with its own heading (`## Milestone <name>`), and
   write the `feature_inventory` ids and the source file names as they are (`uart_log`, `uart.c`):
   `scripts/fidelity_draft.py` reads the log by heading, id and file name when it drafts the Phase 7.5
   report. It never reads prose it cannot match, so an entry that names no id is simply not found.

**Bring-up order (the iteration order for the loop above).** Establish the foundation before the
application, and prove each tier before climbing to the next:

1. **Boot / startup + reset** - startup file, vector table, reset handler, and the SystemInit path
   are correct for the new part/core.
2. **Clocks / PLLs** - the generated `clock_config.c` matches the manifest's clock plan; core and
   peripheral clock roots are what each IP expects.
3. **Memory** - linker script regions, heap/stack sizing, and any MPU / cache configuration match
   the new part's memory map (feasibility numbers from Phase 2).
4. **Core peripherals** - in order of hardware necessity: power, pin mux (the generated
   `pin_mux.c`), GPIO, then the buses the application rides on.
5. **Higher-level peripherals** - DMA, timers, and comms peripherals on top of the proven buses.
6. **Main application functionality** - data transfer and the rest of the functional intent, only
   once every tier below is in place.

Per `migration_shape`: Shape A authors the single main `.c` from scratch (implementing the
functional intent with SDK `fsl_*` APIs and the generated pin/clock config, following the bring-up
order); Shape B carries the preserved APPLICATION files in verbatim and authors the HAL/BSP/glue
around them in bring-up order. Either way, the checkpoint loop (integrate -> build -> flash/verify
-> user sign-off -> advance) applies per milestone.

YOU decide the milestone boundary - a coherent, independently-verifiable unit of work, typically
a single peripheral (or one bring-up tier above), small enough that a failure points at the delta
you just added. Save meaningful per-milestone state (a build log, and any
`diagnose_crash`/`snapshot` capture) under `./output/debug/` so a regression can be

traced to the milestone that introduced it. `mcu-runtime-debug` also documents the interactive
VSCode MCUXpresso debug path.

**The last milestone is always `end_to_end` (the user's own test).** After the last feature
milestone is signed off, do NOT end Phase 7. Run `J milestone start --name end_to_end`, and then:

1. Build the whole project once more and run the three checks of step 4 on it.
2. Test everything that can be tested without the user: with a probe, flash the final image through
   `mcu-runtime-debug` (its own budget: `debug_budget.py start --milestone end_to_end`, then `flash`
   before the flash) and check the console, the RTT and the fault registers for every feature; without
   a probe, say which checks were skipped and why.
3. Write the MANUAL STEPS the user must do on their own board, one numbered list: what to connect,
   what to press or send, what they should see for each feature id of the `feature_inventory`. Save
   it to `./output/end_to_end_test.md` and present it (with the features you could not test).
4. STOP and wait for the user's result. This stop is never covered by the opt-out "proceed
   through the remaining milestones without asking again". Offer the options `Tested, all good`,
   `There is an issue to address first` and `Skip the end-to-end test`.
5. `Tested, all good` (or an equal approval): record the sign-off with
   `J approve --gate milestone:end_to_end --answer "<verbatim>"`, then `J milestone complete --name
   end_to_end`. An issue: stay in this milestone, fix at the lowest failing tier, build and check
   again, and present the changed list. `Skip the end-to-end test`: record
   `J decision --topic end_to_end_skip --question "<the question>" --answer "<verbatim>"`; this is
   the only way to end Phase 7 without the sign-off, and the skip is named in the Phase 7.5 report
   and the Phase 8 README.

Phase 7 cannot end (and Phase 7.5 cannot start) until `end_to_end` is signed off with the user's own
approval, or the skip is recorded. No feature milestone can start after `end_to_end` is complete.
Phase 7.5 and Phase 8 reuse the evidence and the manual steps of `end_to_end_test.md`; they do not
ask the user to test again.
