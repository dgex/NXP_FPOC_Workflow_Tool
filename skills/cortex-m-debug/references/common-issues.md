# Common Cortex-M Debug Issues - Catalog

The patterns we and our customers hit most, with the register/behavior **signature** that identifies
each and the concrete **fix**. Match the decoded fault (from `fault-registers.md`) to a row here.

## Table of contents
1. Faults & crashes (null deref, stack overflow, divide/unaligned, NULL call, coprocessor)
2. Startup hangs (before main)
3. Interrupt issues (pointer to interrupts.md)
4. Multicore & cache coherency
5. MRU / MSI inter-core mailbox
6. DET / development-error patterns (AUTOSAR/Platform drivers)
7. When and how to escalate

---

## 1. Faults & crashes

| Signature | Root cause | Fix |
| --- | --- | --- |
| `HFSR=0x40000000` (FORCED) and nothing else obvious | A configurable fault escalated because its handler was disabled | **Decode CFSR** - the real cause is there. Enable Usage/Bus/MemManage handlers in SHCSR during bring-up so faults report precisely. |
| `BFSR.PRECISERR`, `BFARVALID=1`, `BFAR~0x0`, stacked PC in your code | **NULL / near-NULL pointer dereference** | Find the pointer used at the stacked PC's `file:line`; add init/guard. |
| `BFSR.PRECISERR`, `BFAR` in `0x4000_xxxx` peripheral range | Accessed a peripheral whose **clock/power isn't enabled** | Enable the peripheral clock gate before touching its registers. |
| `BFSR.IMPRECISERR` (BFAR invalid) | A **buffered write** failed later - bad pointer in a recent store | Add `__DSB()` after suspicious stores to make it precise; inspect recent writes. |
| `UFSR.UNALIGNED` | Unaligned 32-bit access (packed struct, `uint32_t*` on odd address, bad `memcpy` cast) | Use aligned types / `__packed` accessors / byte copies. |
| `UFSR.DIVBYZERO` | Divide by zero (with DIV_0_TRP set) | Guard the divisor. |
| `UFSR.UNDEFINSTR` or `UFSR.INVSTATE` | Jumped to data/garbage or a function pointer with Thumb bit clear | Smashed/uninitialized function pointer; check vtables, callbacks, and stack integrity. |
| `UFSR.NOCP` (No coprocessor) | Used the FPU without enabling **CP10/CP11 in CPACR** | Enable FPU access early in startup (SystemInit usually does this - verify it wasn't stripped). Real case: UsageFault NOCP seen on power-down/up when CPACR wasn't restored. |
| Stacked **PC=0x00000000**, **LR=0xFFFFFFFF**, `HFSR.FORCED` | Branched through a **NULL/garbage function pointer** - a callback/handler pointer was never set or got overwritten | Initialize the callback before it can be invoked; check for a race where an event arrives before registration. Real case: BLE peripheral HardFaults right after central connects, stacked PC=0 -> a NULL callback on the connect path. |
| `CFSR.STKOF` (M33+) or `MMFSR.MSTKERR`, escalated to `HFSR.FORCED`; crash only on a deep path (TLS, printf-float, recursion) | **Stack overflow** | Increase the task/main stack for that path; add an MPU stack guard or set PSPLIM/MSPLIM to catch it precisely. Real cases: `lwip_httpssrv_mbedTLS` TLS handshake stack overflow; L2CAP handler bus fault (stack overflow) on a malformed/short frame in the transaction-failure path. |
| `MMFSR.DACCVIOL`, `MMARVALID=1`, MMFAR points into a task stack or buffer | MPU denied a data access - often a stack overrun hitting an MPU guard, or a buffer crossing a region boundary | Resolve MMFAR to the region; enlarge/relocate the buffer or fix the pointer. Real case: MPU data-access-violation fatal fault during TCP-TX (buffer/stack pressure under load). |
| Buffer at a fixed address **overlaps `ucHeap`/stack**, device faults mid-operation | Linker placement collision | Move the fixed buffer or resize heap/stack so ranges are disjoint (check the `.map`). Real case: USB DFU staging buffer overlapping FreeRTOS `ucHeap`, download aborts and HardFaults. |

## 2. Startup hangs (before `main()`)

Halt the core, read **PC** (where it's stuck), **LR** (caller), and **SP** (invalid SP = startup
corrupted it). Then match:

| Symptom | Root cause | Fix |
| --- | --- | --- |
| HardFault immediately at reset (`HFSR.VECTTBL`) | Vector table not at the reset address, or VTOR not set | Verify vector-table placement in the linker script; set VTOR before enabling interrupts. |
| Hang in `init_data_bss()` / data copy loop | Linker copy-table symbols wrong (`__DATA_ROM/RAM/SIZE`) | Fix LMA/VMA and copy-table symbols in the linker script. |
| ECC fault right after reset | ECC SRAM not initialized before first read, or wrong init write width | Initialize ECC SRAM as the very first op after SP setup, before any variable access; use the RM-specified write size. |
| Secondary core hangs at startup | Core-ID (MPIDR) detection failed / wrong per-core stack | Verify core-ID read and per-core stack symbols. |
| Hang in external RAM access early | External memory controller (FlexSPI/SEMC) not initialized yet | Move external-RAM use after memory-controller init; check DCD/boot header. |

## 3. Interrupt issues
See `interrupts.md` for the full NVIC delivery-chain checklist (enabled? masked? priority? vector?
source cleared?) and the "fires once / fires forever / never fires" signature table.

## 4. Multicore & cache coherency

| Symptom | Root cause | Fix |
| --- | --- | --- |
| Core B reads a stale value Core A wrote | Core A's write is in cache, not flushed to shared SRAM | Core A **cleans (flushes)** cache after writing; Core B **invalidates** before reading. |
| DMA reads wrong data | CPU wrote cacheable memory; DMA sees stale SRAM | Put DMA buffers in **non-cacheable** section (`.ncache`), aligned to cache-line size. |
| Shared variable always reads 0 / stale | Variable in cacheable region, no invalidation | Place inter-core shared data in a **non-cacheable/shareable** section; use `DSB`/`DMB` around access; never use plain globals for inter-core comms. |
| M7 core doesn't survive when the A-core reboots | M7 loses clocks/power or shared resources when A-side resets | Coordinate reset domains; ensure M7 clocks/power are independent or handle the reset notification. (Real case: NavQ95 M7 doesn't survive A55 reboot.) |

## 5. MRU / MSI inter-core mailbox

| Symptom | Root cause | Fix |
| --- | --- | --- |
| Transmit returns `E_NOT_OK` | Mailbox still full - receiver hasn't consumed the previous message | Receiver must read all mailboxes before the transmitter can send again; reset the channel to force-clear if stuck. |
| Receiver ISR never fires | Mailbox IRQ not enabled / not in the target core's interrupt-controller config | Enable the mailbox IRQ in the target core's config and its NVIC ISER. |
| ISR fires repeatedly | The MSI/mailbox interrupt wasn't cleared in the ISR | Clear the directed-CPU-interrupt / mailbox flag at the start of the ISR. |

## 6. DET / development-error patterns (AUTOSAR / Platform drivers)

If the driver stack uses AUTOSAR DET, set a breakpoint on `Det_ReportError()` - its args (module,
instance, service, error code) name the failure. Common Platform codes: `PLATFORM_E_UNINIT` (API
before `Platform_Init()`), `PLATFORM_E_ALREADY_INITIALIZED` (init called twice), `PLATFORM_E_PARAM_*`
(bad pointer/config/value). Enable DET (`PLATFORM_DEV_ERROR_DETECT == STD_ON`) in bring-up.

## 7. When and how to escalate

Try first: read the chip UM configuration tips (MPU+cache sequence, region errata), verify IM
external assumptions, search existing Jira for the same signature, enable DET, and decode the fault
registers to the exact failure point.

Escalate with these artifacts:

| Situation | Provide |
| --- | --- |
| Fault in a path you can't trace | CFSR/HFSR/MMFAR/BFAR values, PC/LR at fault, SP, MPU region config |
| Differs across derivatives of the same IP | Errata list, exact derivative + silicon revision, register dump |
| Multicore issue persisting after cache/barrier fixes | Memory map, shared-variable addresses, cache config, core boot sequence |
| Startup hang on a new derivative | JTAG trace of the hang location, linker `.map`, startup assembly listing |
