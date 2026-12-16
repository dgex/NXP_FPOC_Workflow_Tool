# Debug Workflow - Probes, Attach, and Tooling

How to actually get a session in front of the fault. Choose the probe/flow that matches the target,
then use the capture recipe in `fault-registers.md`.

## Debug interfaces: SWD vs JTAG vs cJTAG

- **SWD (Serial Wire Debug)** - 2 pins (SWDIO/SWCLK). Default for most Cortex-M work; preferred on
  pin-constrained designs. Use for single-core MCX/Kinetis/LPC/RT/RW parts.
- **JTAG** - 4-5 pins; needed for daisy-chained/multicore or when trace requires it. On some SoCs a
  specific core is only reachable over JTAG (e.g. i.MX95 Cortex-M7 debugged over JTAG at J30, *not*
  the SWD connector).
- **cJTAG** - compact JTAG, fewer pins. The parts support switching sequences between JTAG<->SWD/cJTAG
  via the MDM-AP; if a probe can't connect, a wrong/incomplete switch sequence is a suspect.

Trace/observation features available on Cortex-M: **DWT** (watchpoints, cycle counter), **ITM**
(printf-style SWO trace), **FPB** (flash breakpoints), **TPIU/ETM** (instruction trace on M7/M33).

## Probes and what they buy you

| Probe | Notes |
| --- | --- |
| **LinkServer** (NXP) | Native to MCUXpresso. On a fault it feeds the **Faults view** which auto-decodes CFSR/HFSR/BFAR/MMFAR, stacked registers, and the faulting `file:line`. Best default for NXP parts. |
| **SEGGER J-Link** | Broad support, RTOS-aware backtraces, fast. Use `-device <part>` (e.g. `MIMX9596_M7`), `-if JTAG|SWD`, `-speed`. Good when you need attach-to-running. |
| **CMSIS-DAP / on-board debuggers** | Fine for basic step/breakpoint; fewer trace features. |
| **PEmicro** | Supported by MCUXpresso as an alternative to LinkServer. |

## Attach vs launch - and the boot-order gotcha

- **Launch** = load the image and reset into it. Normal for standalone MCUs.
- **Attach** = connect to an already-running core without resetting. Needed when the core isn't
  debug-ready straight out of reset.

**Boot-order gotcha (multicore SoCs like i.MX):** on i.MX95 the Boot ROM starts the Cortex-A55 first,
and the **Cortex-M7 is not accessible over the probe until the boot image has enabled the CM7 power
and clock domains**. A Cortex-M33 acting as System Control Processor (SCP) manages those domains.
Symptoms: J-Link connect times out or "core not found". Remedy: let the board boot the image from
SD/flash first, then **attach** to the running M7 (a system reset does *not* bring CM7 to a
debug-ready state). Verify connectivity first with the standalone J-Link commander (`connect` ->
expect "Found Cortex-M7 / Connected to target") before launching the IDE session.

## MCUXpresso Faults view (fastest path for NXP parts)

When a fault occurs during a LinkServer debug session, the Faults view auto-appears and shows:
- Fault type (e.g. "UsageFault: Divide by Zero") and the action taken ("Hard Fault generated").
- The faulting **source file:line** and the **caller** (resolved from stacked PC/LR).
- All 8 stacked registers (PC, LR, PSR, R0-R3, R12).
- Decoded fault status registers: HFSR, CFSR (UFSR/BFSR/MMFSR), BFAR, MMFAR, and SFSR/SFAR on M33+.

For **non-LinkServer** probes the fault may leave the app spinning in the default handler
(`while(1)`), so you must **manually pause** to observe it. The same capability exists as the *Fault
Diagnostics view* in MCUXpresso for VS Code during a `mcuxpresso-debug` session.

## GDB essentials for embedded (west / J-Link GDB server)

The app must contain symbols. Core commands:

| Command | Use |
| --- | --- |
| `monitor reset` | Reset the MCU via the probe back to Reset_Handler. Do this before retrying after a fatal error. |
| `continue` / `c` | Run until breakpoint / watchpoint / fault. |
| `break main` | Confirms symbols + source mapping work. |
| `break file.c:line`, `break Func` | Source / function breakpoints. |
| **Break on fault handlers** | Set breakpoints on `HardFault_Handler`, `BusFault_Handler`, etc. so you stop *at* the fault with a valid stack and usable backtrace - before the app spins in `0xDEADBEEE`/`while(1)`. This is the single most useful embedded-GDB habit. |
| `where` / `bt` | Backtrace. If you're in a fatal handler, this shows the trap - recover the pre-fault frame from stacked registers (see fault-registers.md). |
| `frame <n>`, `info locals`, `info args` | Inspect a specific frame. |
| `x/8xw $psp` (or `$msp`) | Dump the stacked exception frame. |
| `p/x $xpsr`, `p/x $lr`, `info registers` | CPU state / EXC_RETURN. |
| `info line *0x<addr>` | Resolve an address to source. |

**RTOS backtraces caveat:** With LinkServer + FreeRTOS, a fault inside a *task* context may show the
backtrace of the initial bare-metal context (the one that started the scheduler) instead of the
faulting task, because the task stack is on PSP and the reported frame is the trap. Recover the real
frame by reading PSP and the stacked registers manually (see fault-registers.md sections 2-3). RTOS-aware
proxies (and some J-Link configs) display the task backtrace directly.

## Quick decision guide

```
Standalone MCU (MCX/Kinetis/LPC/RT/RW)      -> SWD + LinkServer, launch, use Faults view
Need RTOS-aware / attach-to-running          -> J-Link, attach
Multicore i.MX (M7 alongside A-core)         -> boot from image first, then JTAG + attach to running M7
Non-LinkServer probe, app spins in while(1)  -> set breakpoints on *_Handler, or manually pause + decode
```
