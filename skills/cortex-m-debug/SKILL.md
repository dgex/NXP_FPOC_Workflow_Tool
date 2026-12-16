---
name: cortex-m-debug
description: >
  Diagnose and debug NXP Arm Cortex-M MCU firmware issues - hard faults, bus/usage/memmanage/secure
  faults, stack overflows, interrupts that don't fire, startup hangs, MPU/memory-boundary violations,
  cache coherency, and multicore problems. Use this whenever a user is investigating a crash, fault,
  hang, exception, or "why isn't my ISR firing" on Cortex-M0/M0+/M3/M4/M7/M33/M55 parts (i.MX RT,
  MCX, Kinetis, LPC, RW/IW wireless MCUs, S32, etc.), when they paste fault-register dumps (CFSR,
  HFSR, BFAR, MMFAR, SFSR), stacked-register values, GDB/LinkServer/J-Link backtraces, or MCUXpresso
  Faults-view output, or when they ask about the Cortex-M fault architecture, exception entry,
  NVIC/interrupt debugging, MPU regions, linker/stack layout, or debug-probe setup. Trigger even when
  the user doesn't say "Cortex-M" explicitly but describes an MCU crash, HardFault_Handler, a
  while(1) trap, PC=0x00000000 / 0xFFFFFFFF, DEADBEEF, or a device that resets/hangs.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Any OS with Python 3 for the fault decoder (scripts/decode_fault.py). Reading a live target needs the jlink MCP server and a supported debug probe; a pasted crash dump needs neither.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read Write Glob AskUserQuestion mcp__jlink__diagnose_crash mcp__jlink__snapshot mcp__jlink__read_register mcp__jlink__read_registers mcp__jlink__read_memory
---

# Cortex-M MCU Debugging

Systematic diagnosis of firmware faults on NXP Arm Cortex-M parts. The goal is to move from a vague
symptom ("it crashed", "the board hangs", "my interrupt never fires") to a precise root cause -
faulting instruction, offending address, and the code path that got there - using the hardware's own
fault-reporting machinery rather than guesswork.

## How this skill is invoked

This skill is the fault-diagnosis authority for NXP Cortex-M crashes. It runs in two ways:

- **Standalone** - a user pastes a crash dump (CFSR/HFSR/BFAR, stacked registers, a backtrace) or
  describes a hang/reset, and you diagnose it from that evidence.
- **Delegated during runtime bring-up** - the `mcu-runtime-debug` skill (and, above it, the
  `board-migrator` orchestrator's Phase 7 flash/verify loop) hands you a fault it captured on real
  hardware and asks for the classification + root cause. When such a LIVE `jlink` MCP session is
  available, you are not limited to pasted text: capture the state directly with `diagnose_crash`
  and `snapshot`, and read individual registers/memory with `read_register` / `read_registers` /
  `read_memory` (e.g. `xPSR`, `CFSR`, `HFSR`, `BFAR`, `MMFAR`, the stacked frame). Feed the raw
  register values through `scripts/decode_fault.py` and return the decoded diagnosis. In a migration
  context the caller then maps that decoded cause to a lower-layer file (pin mux / clock / instance
  base / DMA-IRQ / linker sizing) - that layer-mapping step belongs to the caller, not here.


## Why this skill exists

Cortex-M faults are highly diagnosable *if* you read the right registers before the state is lost.
The processor stacks a snapshot of the crash automatically and records the cause in memory-mapped
status registers. Most "mysterious" crashes are one of a small number of well-understood patterns
(null-pointer deref, stack overflow, unaligned/divide-by-zero, wrong vector table, uninitialized
peripheral, cache/DMA coherency). The mistake that wastes hours is stepping randomly instead of
decoding the fault the silicon already captured for you.

## How to work through a fault

Follow this loop. Read the referenced files only when you reach the step that needs them.

1. **Capture the crash state before it's lost.** On any stop, first determine *whether you are even
   in a fault handler*: read `xPSR` (or `IPSR`) - if the `ISR_NUMBER` field (bits 8:0, mask `0x1FF`)
   is non-zero the core stopped inside an exception. If the app is spinning in a `while(1)` trap /
   `HardFault_Handler` / `0xDEADBEEE`, the backtrace at that point is the *trap*, not the bug - you
   must recover the pre-fault frame. See `references/fault-registers.md` for the exact read sequence,
   how to pick the correct stack (MSP vs PSP, secure vs non-secure) from `EXC_RETURN` in LR, and how
   to read the 8 hardware-stacked registers (R0-R3, R12, LR, PC, xPSR).

2. **Decode the fault status registers.** Read `HFSR`, `CFSR` (which packs `MMFSR`/`BFSR`/`UFSR`),
   `BFAR`, `MMFAR`, and on M33+ `SFSR`/`SFAR`. Decode the bits to a specific cause. This single step
   usually names the bug class (e.g. "UsageFault: unaligned access", "BusFault: precise data access
   at 0x0", "stack overflow -> forced HardFault"). Full bit-by-bit decode tables, addresses, and a
   ready-to-run decoder script are in `references/fault-registers.md`. Prefer running
   `scripts/decode_fault.py` over decoding bits by hand - it's faster and less error-prone.

3. **Resolve the faulting PC and its caller to source.** The stacked PC is the instruction that
   faulted; the stacked LR is (usually) its caller. Map both to `file:line` from the ELF. A stacked
   `PC=0x00000000` or `LR=0xFFFFFFFF` means execution branched through a NULL/garbage function pointer
   - look for uninitialized callbacks, corrupted vtables, or a smashed stack.

4. **Confirm the class and fix it.** Match the decoded cause against the catalog in
   `references/common-issues.md`, which lists the patterns we and our customers hit most often (with
   real signatures like `HFSR=0x40000000` FORCED, `CFSR.STKOF`, `PC=0`, MPU DACCVIOL, cache/DMA stale
   reads) and the concrete fix for each.

## Choosing the right sub-topic

Pull in the reference that matches the symptom. Don't preload everything.

| Symptom / question | Read this |
| --- | --- |
| Any fault, exception, "HardFault", crash dump, decoding CFSR/HFSR/BFAR, stacked registers, EXC_RETURN | `references/fault-registers.md` |
| Interrupt/ISR never fires, fires twice, fires forever, wrong priority, NVIC/vector-table questions | `references/interrupts.md` |
| Stack overflow, MPU violation, "which region", `.data`/`.bss` wrong, linker map, heap vs stack, memory boundaries | `references/memory-and-mpu.md` |
| Hang before `main()`, reset loop, ECC init, VTOR wrong, secondary core won't start | `references/common-issues.md` (Startup Hang) |
| Multicore: stale shared data, DMA reads garbage, cache coherency, MRU/MSI mailbox | `references/common-issues.md` (Multicore) |
| How do I actually attach/step: GDB commands, LinkServer vs J-Link, MCUXpresso/VS Code Faults view, SWD vs JTAG, attach-vs-launch | `references/debug-workflow.md` |
| Full catalog of common NXP/customer bugs with signatures and fixes | `references/common-issues.md` |

## Working principles

- **Read before you step.** Fault status registers are volatile relative to your understanding, not
  the silicon - but the pre-fault *stack* can be overwritten by a sloppy handler. Capture PC/LR/SP
  and the status registers first; single-step later.
- **Trust the address registers only when marked valid.** `BFAR` is meaningful only when
  `CFSR.BFARVALID` is set; `MMFAR` only when `CFSR.MMARVALID` is set. On imprecise bus faults
  (`IMPRECISERR`) the address is *not* reliable - the write was buffered; look at recent stores.
- **A "HardFault" is usually an escalation.** `HFSR.FORCED` (bit 30) means a configurable fault
  (Usage/Bus/MemManage) escalated because it was disabled or a handler faulted. Enable the
  configurable fault handlers (SHCSR) early in bring-up so faults report precisely instead of all
  collapsing into HardFault.
- **State the evidence in the answer.** When you conclude a root cause, cite the exact register
  values and decoded bits that prove it (e.g. "`CFSR=0x00008200` -> BFSR.PRECISERR + BFARVALID,
  `BFAR=0x00000000`, stacked `PC=0x000012a4` in `sensor_read()` -> NULL-pointer dereference").
  This is how a reader trusts the diagnosis and how the same skill stays useful across thousands
  of different crashes.
- **Escalate with the right artifacts.** If the cause isn't in the code path you can trace, hand off
  the fault register values, PC/LR at fault, SP, MPU region config, chip derivative + silicon
  revision, and linker map - see the escalation guidance in `references/common-issues.md`.

## Output

Respond directly in chat with the diagnosis. A good fault write-up has: (1) the decoded fault type in
one line, (2) the evidence (register values + decoded bits + faulting `file:line`), (3) the root
cause, (4) the fix, and (5) how to confirm. Use a Mermaid diagram when the control flow
(exception entry, escalation path, multicore handshake) is clearer drawn than described. Only write
to a file if the user explicitly asks for one.
