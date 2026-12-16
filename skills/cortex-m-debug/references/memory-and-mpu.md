# Memory Boundaries, Stack & MPU (Cortex-M)

Many faults are really *memory placement* problems: a stack grew into something, a pointer left its
region, a section landed in the wrong memory, or the MPU denied an access. This file covers how to
reason about the address space, catch stack overflow, and interpret MPU faults.

## Table of contents
1. The Cortex-M address map at a glance
2. Linker sections & where things live
3. Stack: layout, overflow, and how to catch it
4. Heap vs stack collisions
5. The MPU: regions, attributes, and decoding violations
6. Cache & memory-attribute pitfalls (M7)

---

## 1. Cortex-M address map at a glance

| Range | Region | Notes |
| --- | --- | --- |
| `0x00000000`-`0x1FFFFFFF` | Code (flash / ITCM / boot ROM) | Reset vector + initial SP live at `0x0` (or wherever VTOR points). Executing here is normal. |
| `0x20000000`-`0x3FFFFFFF` | SRAM (incl. DTCM, bit-band on some parts) | `.data`, `.bss`, heap, stacks. |
| `0x40000000`-`0x5FFFFFFF` | Peripherals | Device memory. Access to an unclocked/ungated peripheral -> **BusFault**. |
| `0x60000000`-`0x9FFFFFFF` | External RAM (FlexSPI/SEMC/QSPI) | Only valid after the external memory controller is initialized. |
| `0xE0000000`-`0xE00FFFFF` | Private Peripheral Bus (PPB) | SCB, NVIC, MPU, SysTick, debug (DWT/ITM/FPB). Fault registers live here. |

A **BusFault at an address near `0x0`** is almost always a NULL-pointer dereference. A fault in the
`0x6000_0000+` range early in boot usually means external memory wasn't initialized yet.

## 2. Linker sections & where things live

The startup code copies `.data` from flash (LMA) to RAM (VMA) and zeroes `.bss`. Bugs here cause
"variable has the wrong value from the very first read":

| Symbol / section | Meaning | If wrong |
| --- | --- | --- |
| `__DATA_ROM` / `_sidata` | Flash source of initialized data | `.data` initialized with garbage |
| `__DATA_RAM` / `_sdata`/`_edata` | RAM dest of `.data` | overlap -> corruption |
| `__START_BSS`/`__END_BSS` (`_sbss`/`_ebss`) | zero-init region | uninitialized globals nonzero |
| `_estack` / `__StackTop` | initial MSP value (top of stack) | immediate fault/hang at reset |
| VTOR / `__Vectors` | vector table placement | HardFault (VECTTBL) at reset |

Read the **`.map` file**: confirm each section's VMA/LMA and that RAM regions don't overlap. When a
global "reads wrong from the start", suspect the copy table / linker script, not the code.

## 3. Stack: layout, overflow, and how to catch it

The stack grows **downward** (toward lower addresses) from `_estack`. Overflow means SP dropped below
the allocated stack region into `.bss`/`.data`/another task's stack.

**Signatures of stack overflow:**
- `CFSR.STKOF` (stack overflow, Cortex-M33+ dedicated bit) escalating to `HFSR.FORCED`.
- `MMFSR.MSTKERR` (bit 3) - the hardware couldn't stack the exception frame because SP is in an
  MPU-protected region -> SP walked off the end.
- Corrupted stacked PC/LR (garbage, `0x00000000`, `0xFFFFFFFF`) - the frame was written over.
- Works until a deep call chain (e.g. TLS handshake, printf with float, deep recursion) then crashes.

**Real example:** `lwip_httpssrv_mbedTLS` on frdmmcxa577 - `CFSR.STKOF` -> forced HardFault during the
TLS handshake because the mbedTLS/lwIP path needs a bigger stack than was sized. Fix: increase the
task/main stack size for that path.

**How to catch it deterministically:**
- **MPU guard region:** place a small, no-access MPU region at the *bottom* of each stack. Overflow
  then faults precisely (MMFSR.DACCVIOL / MSTKERR at the guard) instead of silently corrupting memory.
- **Fill pattern / high-water mark:** fill the stack with a known pattern (e.g. `0xA5A5A5A5`) at init
  and scan for the lowest untouched word to measure peak usage. FreeRTOS `uxTaskGetStackHighWaterMark`
  does this per task.
- **FreeRTOS `configCHECK_FOR_STACK_OVERFLOW`** (1 or 2) with a `vApplicationStackOverflowHook`.
- **PSPLIM/MSPLIM** (Cortex-M33+): set the stack-limit registers so an overflow faults immediately
  with `CFSR.STKOF`.

## 4. Heap vs stack collisions

Heap (`malloc`) typically grows up from `end`/`__HeapBase`; the stack grows down from `_estack`. In a
single-region layout they can collide. A classic real bug: a buffer/section (e.g. a USB DFU staging
buffer at a fixed address) **overlaps `ucHeap`** or the stack, so writes corrupt allocator metadata
and the device HardFaults mid-transfer. Verify from the map that fixed-address buffers, the heap, and
all stacks occupy disjoint ranges.

## 5. The MPU - regions, attributes, decoding violations

The MPU divides the address space into regions with access permissions and memory attributes. A
disallowed access raises a **MemManage** fault.

**Decoding an MPU fault** (from `common-issues.md` / `fault-registers.md`):
- `MMFSR.IACCVIOL` (bit 0): tried to **execute** where you may not - region is execute-never (XN), or
  no region covers the PC. Check that code/flash/ITCM regions are executable.
- `MMFSR.DACCVIOL` (bit 1): **data** read/write denied. Read `MMFAR` (valid iff `MMARVALID`) for the
  offending address, then find which region *should* cover it and why permission was denied
  (privileged-only vs unprivileged, read-only, or no region at all).
- `MMFSR.MSTKERR`/`MUNSTKERR`: SP in a protected region - stack overflow (see section 3).

**Reconfiguration ordering (critical, esp. Cortex-M7):** reprogramming MPU regions without the right
sequence causes spurious faults or stale cache attributes. The safe sequence is:
`DMB` -> disable MPU -> reprogram regions -> `DSB` -> `ISB` -> enable MPU. On M7, also mind the
**Region 0 / background-region errata**: if the background region or Region 0 isn't set
execute-never/inaccessible, speculative accesses can raise unexpected faults. Configure a
catch-all background region.

## 6. Cache & memory-attribute pitfalls (Cortex-M7)

M7 has L1 I/D cache; attributes come from the MPU (or default map). These bite hard:
- **DMA reads stale data / writes lost:** CPU wrote to *cacheable* memory that hasn't been flushed, or
  read cacheable memory the DMA updated without invalidation. Fix: put DMA buffers in a
  **non-cacheable** section (`.ncache`) aligned to the cache-line size, or explicitly
  clean (flush) before DMA-read-from-memory and invalidate before CPU-read-after-DMA.
- **Inter-core shared variable always reads stale / 0:** shared buffer is cacheable; the other core's
  write sits in *its* cache. Place shared data in a non-cacheable/shareable section and use `DSB`/`DMB`
  barriers around access. (See multicore section of `common-issues.md`.)
- **Standby/lowpower + ECC SRAM:** entering standby without cleaning cache can produce ECC errors on
  wakeup. Clean cache before power transitions.
- **Unaligned access to Device/Strongly-ordered memory** always faults regardless of UNALIGN_TRP.
