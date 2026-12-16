---
name: mcu-runtime-debug
description: Flash an NXP board and debug its runtime behavior with any probe, through the jlink MCP server (SEGGER J-Link by default, or the OpenOCD / Black Magic backends for ST-Link, CMSIS-DAP, FTDI and others). Reads the build's runners.yaml for the device, .elf, and runners (nothing hardcoded), brings up a GDB server, and captures the debug-console log over the auto-discovered UART/VCOM serial port (where most SDK examples route PRINTF). Flashes the image, breakpoints main/HardFault_Handler/DefaultISR, and triages faults with diagnose_crash, snapshot, and gdb_backtrace - mapping each fault back to a lower-layer file (wrong pin mux, missing clock enable, wrong instance base, DMA/IRQ misconfig, linker/heap/stack sizing). Enforces a strict session bring-up + halt discipline so GDB commands are never issued while the core is running. Invoked standalone to flash and troubleshoot a built firmware, or by the board-migrator orchestrator as its delegated flash/runtime-verify step.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Requires the jlink MCP server (https://github.com/klievan/jlink-mcp) and a supported probe. Default backend is SEGGER J-Link (PROBE_TYPE=jlink); the same server also drives OpenOCD (ST-Link, CMSIS-DAP, FTDI) and Black Magic Probe backends, so any probe can be used exclusively through the jlink MCP tools. RTT is J-Link-only and is DEFERRED - the debug console is captured over UART/VCOM serial regardless of backend.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read Write Glob Grep AskUserQuestion mcp__jlink__check_setup mcp__jlink__list_devices mcp__jlink__search_devices mcp__jlink__set_device mcp__jlink__get_config mcp__jlink__start_debug_session mcp__jlink__snapshot mcp__jlink__diagnose_crash mcp__jlink__device_info mcp__jlink__halt mcp__jlink__resume mcp__jlink__reset mcp__jlink__step mcp__jlink__read_memory mcp__jlink__write_memory mcp__jlink__read_registers mcp__jlink__read_register mcp__jlink__flash mcp__jlink__erase mcp__jlink__set_breakpoint mcp__jlink__clear_breakpoints mcp__jlink__gdb_server_start mcp__jlink__gdb_server_stop mcp__jlink__gdb_server_status mcp__jlink__gdb_connect mcp__jlink__gdb_command mcp__jlink__gdb_wait mcp__jlink__gdb_load mcp__jlink__gdb_backtrace mcp__jlink__gdb_disconnect mcp__jlink__probe_command mcp__jlink__set_svd_path mcp__jlink__list_peripherals mcp__jlink__read_peripheral mcp__jlink__decode_register
---

# MCU Runtime Debug (flash + fault triage, any probe)

Flash the built image and debug runtime behavior via the `jlink` MCP server. This is the
board-migrator flash/runtime-verify step, usable on its own for any built firmware. Do NOT hand-drive
`arm-none-eabi-gdb` - everything goes through the jlink MCP tools. The serial helper is
`scripts/serial_console.py`.

Paths: `scripts/...` and `references/...` (and files next to this `SKILL.md`) mean files in this
skill's directory; the skill knows its own scripts. Run a script by that location, for example
`python scripts/serial_console.py list`, and keep the working directory at the workspace root, because `./output`
lives there. If you do not know where the skill is, ask the host.

> FAULT DIAGNOSIS IS DELEGATED. This skill owns the FLASH + SESSION + CAPTURE loop and the
> "map the fault to a lower-layer file" step. The actual DECODE and CLASSIFICATION of a Cortex-M
> fault (CFSR/HFSR/BFAR/MMFAR/SFSR bits, stacked-frame recovery, bug-class -> root cause) is owned
> by the `cortex-m-debug` skill - hand it the register values captured by `diagnose_crash` /
> `snapshot` (step 5) rather than re-decoding bits here.


## Probe backend (J-Link default; any probe via OpenOCD / Black Magic)

The jlink MCP server is multi-backend and is the ONLY debug path, for every probe. `PROBE_TYPE`
(`jlink` default, `openocd`, `blackmagic`) is fixed when the server starts. The 31 tools behave the same
on each. With no J-Link attached, point the server at `openocd` or `blackmagic`; do not drop to a CLI
runner. RTT is deferred: the console is always the UART/VCOM serial capture (step 1.5). Backend
variables and the RTT note: [references/probe_backends.md](references/probe_backends.md).

## Session bring-up & halt discipline (READ FIRST)

The GDB server behind these tools is a SYNCHRONOUS remote: it REFUSES every command while the target
is RUNNING and silently discards the failure. That single fact is behind almost all "cannot start a
GDB session" / "reset did nothing" / "cannot halt the processor" symptoms. Follow this ordering
EXACTLY and the session comes up reliably:

1. `check_setup` FIRST. It reports, in one call, what is missing: probe software not found, probe
   not detected (bad cable / not plugged), target device not set, or the probe held by another
   process. Resolve whatever it flags before going further - a probe already owned by a stale GDB
   server or the VSCode debugger is the second most common cause of a session that will not start.
2. `set_device` with a VERIFIED name. A WRONG device name fails in a way that looks like broken
   hardware. If `set_device` does not resolve cleanly, `search_devices` (it searches all ~9800 names
   J-Link supports) or `list_devices`, then set the exact string - never guess a part number.
3. `clear_breakpoints` at the START of every session. Breakpoint comparators armed by a previous
   run can survive into this one and leave the target unbootable or immediately halting; clearing
   them first removes that whole class of "it halts/faults before my code" confusion.
4. `start_debug_session` to bring up the GDB server. Then VERIFY IT ACTUALLY OWNS THE PROBE before
   issuing anything else: startup can return on the spawn before the server has acquired the probe
   (it may report "running" when it has already exited). Confirm with `gdb_server_status` AND a
   `device_info` (which halts + reads registers) - if the register read does not come back, the
   server does not really have the probe: `gdb_server_stop`, check for another holder, and retry
   ONCE. Only proceed when a register read succeeds.
5. HALT BEFORE YOU TOUCH ANYTHING. Before ANY memory/register/breakpoint/reset command, the core
   MUST be stopped. Use `reset` with `halt:true` (stops at the reset vector) or `halt`, then confirm
   it is actually halted (`device_info` / `read_register PC` returns a value). Set breakpoints only
   while halted. Then `resume` when you deliberately want it to run.
6. If a `resume`/`continue` or `reset` "did nothing", the core was running when you sent it - halt,
   confirm stopped, and reissue. Never send a second command assuming the first took; verify state
   between steps. `reset` accepts a `strategy` (see the SEGGER reset-strategy KB) - omit it and let
   J-Link choose unless a specific part needs a particular type.

This discipline is MANDATORY and comes before the numbered loop below; the loop assumes the session
is up and the core is halted when you reach for a GDB-routed tool.


## Edit boundary

Runtime fixes obey the SAME layer boundary as build fixes: only touch HAL/DRIVER, BSP/BOARD,
PORT-GLUE, or BUILD/CONFIG. A crash inside preserved APPLICATION code almost always traces to a
wrong pin/clock/param or a glue defect in the lower layers - fix it there. If a fault can only be
resolved by editing preserved APPLICATION code, STOP and confirm (leaky abstraction -> shim).

## Debug budget (HARD STOP)

Bound the session so it cannot spin forever. The budget is kept ON DISK by
`scripts/debug_budget.py`, not in your head: a new session, or a session after a context reset,
reads the same answer. When ANY limit is hit, STOP, run `summary`, and hand back - do NOT start
another iteration.

- MAX_ITERATIONS = 5. A flash/reset/triage/rebuild cycle is ONE iteration; the 5th failed iteration
  is recorded and then STOPS the loop.
- WALL_CLOCK_BUDGET = 15 min from the FIRST FLASH (not from `start`, so the build and the reading of
  the sources are not counted); checked at the top of each iteration, so it stops even if
  iterations remain. Call `flash` right before each flash: the first call starts the clock, later
  calls change nothing. If you forget it, the first `iteration` starts the clock.
- ONE BUDGET PER MILESTONE when a board-migrator run is in Phase 7: pass `--milestone <name>` to
  every command. A new milestone starts with a fresh budget (its own `budget.<name>.json`); the stop
  of an earlier milestone does not carry over, and a milestone that has not flashed yet has no
  clock running. The limits come from the `debug` block of the migration config
  (`DEBUG_MAX_MINUTES`, `DEBUG_MAX_ITERATIONS` of `load_config.py`); pass them to `start` as
  `--max-minutes` and `--max-iterations`. Without that block the defaults above apply.
- NO-PROGRESS DETECTOR: two consecutive iterations with the SAME signature (same faulting PC/symbol
  AND same last serial line) STOP early - escalate the diagnosis instead.
- The serial reader (step 1.5) is also self-bounded via `--seconds` and `--max-idle` so it frees
  the COM port even if teardown is skipped - not a substitute for explicit teardown in step 6.

Use the script like this (`--out` is the run's `./output`; the state file is
`./output/debug/budget.json`; exit code 0 = continue, 1 = STOP, 2 = usage):

```
python scripts/debug_budget.py start                      # once per milestone, before the first flash
python scripts/debug_budget.py flash                      # right before EVERY flash; the first one starts the clock
python scripts/debug_budget.py check                      # top of EVERY iteration
python scripts/debug_budget.py iteration --pc 0x00009864 \
    --serial-tail "<last console line>" --note "<what you changed>"    # after triage of a failed run
python scripts/debug_budget.py summary                    # at a STOP, writes debug_summary.md
```

In a board-migrator run add `--milestone <name>` to each of these commands, for example
`python scripts/debug_budget.py start --milestone uart_echo --max-minutes 15 --max-iterations 5`.
The output then also shows `MILESTONE=` and `CLOCK=not_started|running`.

- `start` on an existing budget does NOT reset it; it prints `BUDGET_STATE=existing` and the current
  answer. Only `start --force-new` begins a new budget, and that needs a decision from the USER (a
  STOP is not yours to lift). The old state is kept as `budget.json.<time>.bak` (or
  `budget.<name>.json.<time>.bak`).
- Read `BUDGET=` and `REASON=` (`max_iterations`, `wall_clock`, `no_progress`) from the output; on
  `BUDGET=stop` do not flash again.
- With a board-migrator journal in `--out` each iteration and each stop is also journaled
  (`debug.budget`), and `journal.py brief` shows the `DEBUG_BUDGET=` line of the milestone that is
  open now (`DEBUG_BUDGET=not_started` before its first flash). Without a journal the script works
  the same.

A STOP is a normal outcome - report the best diagnosis so far, do not retry "one more time."

## 1. Read runners.yaml, set up the session

Read `<builddir>/runners.yaml` for the values the MCP tools need - do NOT hardcode:
- `--device` for `set_device`: parse in this order - (1) `args.jlink[*]` `--device=<X>` (use
  verbatim, e.g. `--device=MIMXRT798S_M33_0`); (2) fallback `args.linkserver[*]` `--device=<X>`,
  stripping any `:BOARD` suffix (`MIMXRT798S:MIMXRT700-EVK` -> `MIMXRT798S`). Note `config.board_dir`
  and the `elf_file`/`bin_file`/`hex_file` names.
- the `.elf` path (builds sit in `<builddir>`) for `flash` and `gdb_connect`/`gdb_load` symbols.
- the declared runners (used to parse the device string; flash/debug go through the MCP tools for
  whichever backend `PROBE_TYPE` selects, not a CLI runner).

Follow the "Session bring-up & halt discipline" ordering above: `check_setup` -> `set_device` (the
parsed string; `search_devices`/`list_devices` if it does not resolve) -> `clear_breakpoints` ->
`start_debug_session` -> verify the server owns the probe. `start_debug_session` is the recommended
first call once the device is set.

Optional but cheap, right after `set_device`: find the SVD file so that peripheral reads come back
with named fields. `python scripts/svd_find.py --runners <builddir>/runners.yaml`
(add `--sdk <sdk root>` or `--out ./output` when the runners.yaml does not name the SDK) prints
`SVD_PATH=`. On `SVD_STATUS=found` pass that path to the jlink MCP `set_svd_path`; then
`read_peripheral` / `decode_register` decode the registers. On `ambiguous` (for example two cores)
do NOT guess: pick with the user or pass `--core`. On `not_found` carry on with `read_memory` - a
missing SVD is never a reason to stop. The SVD is held by the MCP server process, like the device: if
a tool answers "No target device configured" or "No SVD configured", the server was restarted, so
repeat `set_device` (and `set_svd_path`) once and carry on.

> CONNECT SERIAL BEFORE YOU RESET. The UART/VCOM serial console has a startup race: if the board
> boots before the serial PRODUCER is open, that boot output is gone. Bring the serial producer up
> FIRST (step 1.5, confirmed via `status` showing `opened` non-empty) and only THEN flash or
> `reset`/`resume`. Prefer `reset` (halt) then `resume` so YOU decide when boot output is produced,
> after the console is live. (RTT is deferred - serial is the only console channel here.)

> DEVICE IS SET DYNAMICALLY. `set_device` takes the target at runtime, so you do NOT pre-populate
> the jlink-mcp config file. Only fall back to asking the user (or editing that config) if
> `set_device`/`search_devices`/`list_devices` cannot resolve the string.


## 1.5 Open the UART/VCOM serial console (primary PRINTF log for most examples)

Most SDK examples send `PRINTF` over the debug-probe VCOM port, not RTT. Capture it with
`scripts/serial_console.py`: ONE producer for the whole milestone appends every line to
`<debug>/serial_console.log` (never truncated); you only run short consumer commands against that file.

- `list` shows the ports (probe VCOMs are tagged); `--source-dir <build dir>` auto-detects the baud
  (fallback 115200, `--baud` overrides).
- `produce --dir ./output/debug --source-dir <build dir> --per-port-logs --seconds 1200 --max-idle 300`
  self-detaches and returns at once; with no `--port` it watches every probe VCOM. Needs `pyserial`.
- `status --dir ./output/debug` (its OWN command) must show `opened` non-empty BEFORE you flash, `reset`
  or `resume`; it also tells a silent board (`pid_alive:true`) from a dead producer (`pid_alive:false`).
- Consume with `read` / `wait` only; never open the port yourself.

Full text, the Windows command form and the log-source notes:
[references/serial_console.md](references/serial_console.md).

## 2. Flash (mark the cursor first)

- MARK BEFORE EACH FLASH/RESET so the output you consume belongs to THIS run - WITHOUT killing the
  long-lived producer and WITHOUT truncating anything. `mark` just snaps the consumer cursor to the
  current end of the buffer (loss-free "discard to now"); the full history stays on disk:
  `python scripts/serial_console.py mark --dir ./output/debug`
  Then flash/reset. (Skip the mark on the FIRST iteration - the cursor is already at the start.)

  This replaces the old truncate-the-log clear entirely; there is no sentinel to create or poll.
- RIGHT BEFORE THE FLASH run `python scripts/debug_budget.py flash` (add `--milestone <name>` in a
  board-migrator run). The first call starts the wall clock of the budget; the later calls do
  nothing. Time spent before this point (build, reading, planning) is not counted.
- Flash with the jlink MCP `flash` tool, passing the `.elf` from `runners.yaml` (`flash` accepts
  `.elf`/`.hex`/`.bin`; for a `.bin` also pass the base address). This is the SAME tool regardless of
  `PROBE_TYPE` - a non-J-Link probe (ST-Link/CMSIS-DAP via `PROBE_TYPE=openocd`, or `blackmagic`)
  flashes through the identical MCP call. Do NOT drop to a CLI runner just because there is no J-Link.


## 3. Automated debug loop

0. TOP OF EVERY ITERATION: `python scripts/debug_budget.py check`. On `BUDGET=stop`
   (exit 1) do not flash: run `summary` and hand back (see "Debug budget").

1. `gdb_load` (or `gdb_connect` with `elfFile`) the `.elf` so backtraces resolve to file:line.
2. CONFIRM THE SERIAL PRODUCER IS LIVE FIRST (its `status` showing `opened` non-empty) and the core
   is HALTED (per the halt discipline), then set breakpoints on `main`, `HardFault_Handler`, and
   `DefaultISR` (`set_breakpoint`) - breakpoints are set only while halted - then `resume`. Use
   `gdb_wait` to poll if a `resume`/`continue` times out.
   - LATE-CONNECT RECOVERY: if the log starts mid-line or has no boot banner, once the serial
     producer is confirmed live issue another `reset` (halt) then `resume` to regenerate boot output.

3. WAIT ADAPTIVELY FOR OUTPUT - do NOT sleep a fixed amount (output timing varies ~1s to 60s+). Use
   the CONSUMER `wait` verb: it blocks only until new output appears past the cursor (optionally
   matching a regex), prints it, advances the cursor, and returns. It reads the buffer FILE - it does
   NOT open the port:
   - Any first output: `python scripts/serial_console.py wait \
     --dir ./output/debug --timeout 90`
   - A specific banner (preferred when known): `python scripts/serial_console.py wait \
     --dir ./output/debug --pattern "hello world" --timeout 90`

   It exits 0 (echoing the matched line) the instant a match appears, exits 1 on timeout. Allow AT
   MOST ONE re-wait at a raised timeout (cap `--timeout` at 180); if that also times out, treat it as
   "no output" and go straight to triage (silence is itself a clue, step 5 - use `status` to confirm
   the producer is still alive). Never loop `wait` open-endedly - that is the runaway the Debug
   budget forbids.
4. When the target stops (or the wait returns), capture state:
   - `diagnose_crash` - decodes ARM Cortex-M fault registers (CFSR / HFSR / MMFAR / BFAR / SHCSR),
     exception stack frame, recent errors.
   - `snapshot` - CPU registers, fault status, and stack dump in one call.
   - `gdb_backtrace` (with `full: true` for locals) for the faulting frame and call chain.
   - Consume the new serial output with `read` (`python scripts/serial_console.py read
     --dir ./output/debug`); each line is `[PORT]`-tagged. The last line(s) before the

     fault pinpoint how far init/app got and which VCOM carries the console. (`read --peek` re-reads
     without advancing the cursor; the full buffer is always on disk at `serial_console.log`.)
5. Triage:
   - CLASSIFY THE FAULT VIA `cortex-m-debug` (the fault-diagnosis authority). Once
     `diagnose_crash` / `snapshot` have captured the fault state, hand the raw register values
     (`CFSR`, `HFSR`, `BFAR`, `MMFAR`, `xPSR`/`IPSR`, and the stacked `PC`/`LR`/`SP`) to the
     `cortex-m-debug` skill for the decode + bug-class + root-cause. It owns the bit-by-bit decode
     tables and `scripts/decode_fault.py`, so you do NOT re-decode CFSR/HFSR bits by hand here.
     It distinguishes hardfault escalation, bus fault (bad peripheral base / uninitialized clock
     gate), mem-manage fault, usage fault (unaligned / divide-by-zero), stack overflow, and a stuck
     `DefaultISR` (unhandled IRQ -> peripheral IRQ enabled without a handler or wrong vector). Use
     `read_memory` / `read_register` to fetch any additional register/memory `cortex-m-debug` asks
     for (e.g. a suspect peripheral base or vector).
   - Correlate the log with the fault: the last `PRINTF` before the crash localizes the failing init
     step. Garbled bytes = console baud/clock mismatch (wrong LPUART clock root or divider); total
     silence = wrong console pin mux/clock gate, or a fault before `BOARD_InitDebugConsole` - all
     lower-layer fixes.
   - MAP THE DECODED CAUSE BACK TO A LOWER-LAYER FILE (this layer-mapping is THIS skill's job, not
     `cortex-m-debug`'s): take the decoded fault + faulting address/symbol and fix the root cause in
     the lower layers (wrong pin mux, missing clock enable, wrong instance base, DMA/IRQ misconfig,
     linker/heap/stack sizing), honoring the Edit boundary above.

6. Record the failed iteration: `python scripts/debug_budget.py iteration --pc <faulting
   PC or symbol, or none> --serial-tail "<last console line>" --note "<the fix you are about to
   try>"`. Exit code 1 means STOP (a limit was reached): run `summary`, hand back, do not rebuild.
   Otherwise rebuild, then re-run the loop: `mark` the cursor (step 2), re-`flash`, `reset`,
   re-wait adaptively (step 3) - the persistent producer stays alive the WHOLE time. The budget
   counts the retries. Save captured `diagnose_crash` / `snapshot` / backtrace output under
   `./output/debug/`.

   Only when the milestone is DONE, TEAR DOWN BOTH resources: `gdb_disconnect` / `gdb_server_stop`
   (release the probe) AND stop the serial producer to release the COM port(s):
   `python scripts/serial_console.py stop --dir ./output/debug`

   (it reads `serial.pid` and terminates the producer; idempotent if already stopped). Leaving it
   running holds the port open and blocks the next session and the VSCode debugger. If you ran with
   `--seconds <N>` it may have already self-terminated. (The `mark`/`read`/`wait`/`status` verbs
   never open the port, so they need no teardown.)

## 3b. Runtime clock check (optional, advisory)

Optional and advisory. After the clock milestone builds, compare the core clock the board really runs
with the manifest target (`clock_runtime.py addr`, read 4 bytes with `read_memory` while halted after the
boot code, then `clock_runtime.py compare`). A `fail` is a finding for the clock layer, never the
application. Full procedure: [references/runtime_clock_check.md](references/runtime_clock_check.md).

## Troubleshooting: cannot start GDB / cannot halt (symptom -> fix)

Symptom -> fix table for a GDB server that will not start, a probe that will not halt, or a server that
lost its device after a restart: [references/troubleshooting.md](references/troubleshooting.md).
Check it before the second retry of any connect step.

## 4. Interactive VSCode MCUXpresso debug (for the user)

The user can also debug interactively in VSCode from the same `runners.yaml`. The VSCode debugger and
this skill's GDB server cannot own the probe at the same time: tear one down before starting the other.
Details: [references/interactive_debug.md](references/interactive_debug.md).
