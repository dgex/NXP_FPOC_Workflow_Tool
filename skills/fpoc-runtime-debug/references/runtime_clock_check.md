# fpoc-runtime-debug - runtime clock check (step 3b)

Moved out of SKILL.md to keep the skill text short. SKILL.md keeps the heading and a summary.
Script paths are relative to this skill's directory (see SKILL.md).

`fpoc-pin-clock-config/scripts/clock_check.py` proves that the generated `clock_config.c` claims the
planned frequencies. This step shows what the BOARD runs at, once the firmware has passed
`BOARD_InitBootClocks()`. It needs a manifest with a `core:true` clock target (otherwise the result
is `skip`). The probe work stays here, the arithmetic is in `fpoc-pin-clock-config`:

1. `python <fpoc-pin-clock-config>/scripts/clock_runtime.py addr --elf <elf>` prints `SYMBOL_ADDR=` of
   `SystemCoreClock`.
2. Halt (discipline above) AFTER the boot code ran - for example at the `main` breakpoint - and
   read 4 bytes there with `read_memory`.
3. `python <fpoc-pin-clock-config>/scripts/clock_runtime.py compare --manifest <fpoc_manifest.json>
   --hex "<the 4 bytes>" --elf <elf> --out ./output` prints `RESULT=pass|fail|skip`.

A `fail` is a finding for the clock layer (`clock_config.c`, clock gates, PLL settings), not for the
application. A pass proves the firmware ended up with the planned core clock; it does not measure
the crystal. It is a finding to report, not a gate: do not stop the loop because of it.

> If NO supported probe is attached at all, report that flashing/debugging is blocked and ask the
> user to connect one - do NOT hand-drive GDB or a CLI runner. Everything in this skill goes through
> the jlink MCP tools for whichever `PROBE_TYPE` backend matches the attached probe.
