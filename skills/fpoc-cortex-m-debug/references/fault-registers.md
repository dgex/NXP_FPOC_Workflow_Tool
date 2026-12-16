# Cortex-M Fault Registers - Capture & Decode

This is the core of fault debugging. When a Cortex-M core faults, it (1) automatically stacks a
snapshot of the CPU state and (2) records the cause in memory-mapped status registers inside the
System Control Block (SCB). Decode these and the crash usually explains itself.

## Table of contents
1. Are you even in a fault? (xPSR / IPSR)
2. Pick the correct stack (EXC_RETURN in LR)
3. The 8 hardware-stacked registers
4. Fault status register map (addresses)
5. HFSR decode
6. CFSR decode - UsageFault / BusFault / MemManage
7. SecureFault (SFSR) - Cortex-M33/M35P TrustZone
8. Address registers (BFAR / MMFAR / SFAR) validity
9. The capture recipe (GDB / monitor)
10. Reading the decoded result

---

## 1. Are you even in a fault?

On any stop event, read **xPSR** (or just the **IPSR** view). The low 9 bits are `ISR_NUMBER`
(mask `0x1FF`, sometimes called VECTACTIVE):

- `ISR_NUMBER == 0` -> thread mode, **not** in an exception. Any "crash" here is a hang/loop, not a
  hardware fault - investigate as a logic/watchdog issue.
- `ISR_NUMBER == 3` -> **HardFault**
- `ISR_NUMBER == 4` -> **MemManage**
- `ISR_NUMBER == 5` -> **BusFault**
- `ISR_NUMBER == 6` -> **UsageFault**
- `ISR_NUMBER == 7` -> **SecureFault** (M33+)
- `ISR_NUMBER >= 16` -> external IRQ number `ISR_NUMBER - 16`

If you stopped inside `HardFault_Handler`, a `while(1)` trap, or at `0xDEADBEEE`/`0xDEADBEEF`, the
*current* backtrace is the trap, **not the bug**. You must recover the pre-fault frame from the
stacked registers (below).

## 2. Pick the correct stack - EXC_RETURN in LR

On exception entry the hardware overwrites LR with an **EXC_RETURN** value that encodes which stack
holds the stacked frame. You must read the *right* stack pointer or every stacked value is garbage.

Interpret EXC_RETURN (in LR at fault entry):

| Bit | Meaning |
| --- | --- |
| bit 2 (SPSEL) | 0 -> frame is on **MSP**; 1 -> frame is on **PSP** |
| bit 4 (FTYPE) | 0 -> extended frame (FPU regs also stacked, 26 words); 1 -> basic frame (8 words) |
| bit 6 (S)     | (TrustZone) 0 -> non-secure stack; 1 -> secure stack |

Common values:
- `0xFFFFFFF9` -> return to thread, **MSP**, no FPU
- `0xFFFFFFFD` -> return to thread, **PSP**, no FPU (typical RTOS task)
- `0xFFFFFFF1` -> return to handler, MSP
- `0xFFFFFFE9` / `0xFFFFFFED` -> extended (FPU) frames, MSP / PSP

So: if `LR == 0xFFFFFFFD`, read the stacked frame from **PSP**; if `0xFFFFFFF9`, from **MSP**.
For TrustZone cores also consult the secure/non-secure selection bit to choose MSP_S/PSP_S/MSP_NS/PSP_NS.

## 3. The 8 hardware-stacked registers

At the chosen SP, the hardware stacked (in increasing address order):

```
SP+0x00 : R0
SP+0x04 : R1
SP+0x08 : R2
SP+0x0C : R3
SP+0x10 : R12
SP+0x14 : LR   (return address into the code that was interrupted)
SP+0x18 : PC   (the faulting instruction address)   <-- MOST IMPORTANT
SP+0x1C : xPSR
```

- **Stacked PC** = the instruction that faulted. Resolve it to `file:line` from the ELF.
- **Stacked LR** = who called the faulting function (its return address).
- **Stacked PC = 0x00000000** or **LR = 0xFFFFFFFF** -> branched through a NULL / garbage function
  pointer (uninitialized callback, corrupted vtable, or a smashed stack). This is an extremely common
  real signature (see common-issues.md, BLE peripheral case).

## 4. Fault status register map

Read these directly from their memory-mapped SCB addresses (they read the same on any core; the
symbol `SCB->...` in CMSIS points here):

| Register | Address | Contents |
| --- | --- | --- |
| **HFSR** | `0xE000ED2C` | HardFault Status: VECTTBL, FORCED, DEBUGEVT |
| **CFSR** | `0xE000ED28` | Configurable Fault Status = MMFSR[7:0] + BFSR[15:8] + UFSR[31:16] |
| **MMFAR** | `0xE000ED34` | MemManage Fault Address (valid iff CFSR.MMARVALID) |
| **BFAR** | `0xE000ED38` | BusFault Address (valid iff CFSR.BFARVALID) |
| **SFSR** | `0xE000EDE4` | SecureFault Status (M33+) |
| **SFAR** | `0xE000EDE8` | SecureFault Address (valid iff SFSR.SFARVALID) |
| **SHCSR** | `0xE000ED24` | System Handler Control & State - enable configurable fault handlers here |

## 5. HFSR - HardFault Status Register (`0xE000ED2C`)

| Bit | Name | Meaning |
| --- | --- | --- |
| 1 | VECTTBL | Bus error while reading the vector table - bad VTOR / vector table not present at reset |
| 30 | FORCED | **Escalated** from a configurable fault that was disabled or whose handler faulted. **Then read CFSR** to find the real cause. |
| 31 | DEBUGEVT | Debug event (e.g. BKPT with no debugger) |

`HFSR = 0x40000000` (FORCED alone) is the single most common HardFault value - it always means "the
real fault is in CFSR". Do not stop at HardFault; decode CFSR.

## 6. CFSR - Configurable Fault Status Register (`0xE000ED28`)

CFSR is three sub-registers packed together. Decode the relevant byte.

### 6a. MMFSR - MemManage Fault (CFSR bits 7:0, byte at `0xE000ED28`)

| Bit | Name | Meaning / likely cause |
| --- | --- | --- |
| 0 | IACCVIOL | Instruction access violation - executing in an XN region, or no MPU region covers the PC |
| 1 | DACCVIOL | Data access violation - read/write to an address no MPU region covers, or rights violated |
| 3 | MSTKERR | Error stacking on exception entry - SP in a protected region -> **stack overflow** |
| 4 | MUNSTKERR | Error unstacking on exception return - stack corrupted during the ISR |
| 5 | MLSPERR | Fault during FPU lazy stacking |
| 7 | MMARVALID | MMFAR holds the faulting address |

### 6b. BFSR - BusFault (CFSR bits 15:8, byte at `0xE000ED29`)

| Bit | Name | Meaning / likely cause |
| --- | --- | --- |
| 8 | IBUSERR | Instruction bus error - fetch from invalid memory (bad branch target) |
| 9 | PRECISERR | **Precise** data bus error - when BFARVALID (bit 15) is also set, BFAR points at the exact bad address (e.g. NULL deref, access to unmapped peripheral) |
| 10 | IMPRECISERR | **Imprecise** data bus error - a buffered write failed later; BFAR is **not** reliable. Look at recent stores; disable write buffering to make it precise while debugging. |
| 11 | UNSTKERR | Bus fault unstacking on return |
| 12 | STKERR | Bus fault stacking on entry - bad SP |
| 13 | LSPERR | Bus fault during FPU lazy stacking |
| 15 | BFARVALID | BFAR holds the faulting address |

### 6c. UFSR - UsageFault (CFSR bits 31:16, half-word at `0xE000ED2A`)

| Bit | Name | Meaning / likely cause |
| --- | --- | --- |
| 16 | UNDEFINSTR | Undefined instruction - jumped to data/garbage, or a smashed function pointer |
| 17 | INVSTATE | Invalid state - tried to run in ARM (non-Thumb) state; a function-pointer/vector LSB was not 1 (Thumb bit clear) |
| 18 | INVPC | Invalid PC on exception return - corrupted EXC_RETURN / stack |
| 19 | NOCP | No coprocessor - used FPU without enabling CP10/CP11 in CPACR |
| 20 | STKOF | **Stack overflow** (Armv8-M Mainline: Cortex-M33/M55/M85) - SP went below PSPLIM/MSPLIM. Usually escalates to `HFSR.FORCED` |
| 24 | UNALIGNED | Unaligned memory access (when UNALIGN_TRP enabled) - e.g. `LDM`/`STM` or `uint32_t*` on odd address |
| 25 | DIVBYZERO | Divide by zero (when DIV_0_TRP enabled) |

## 7. SecureFault - SFSR (`0xE000EDE4`, Cortex-M33/M35P with TrustZone)

Set when non-secure code violates a secure boundary. Key bits: INVEP (invalid entry point - missing
SG instruction at a secure gateway), INVTRAN (invalid transition), LSPERR/LSERR (lazy FP secure),
AUVIOL (attribution unit violation - accessed a secure region from NS). SFAR holds the address when
SFARVALID is set. Cross-check against the SAU/IDAU region configuration and the veneer table.

## 8. Address register validity - do not be fooled

- Use **BFAR only when `CFSR.BFARVALID` (bit 15) is set.** If it's an imprecise bus fault, BFAR is
  stale - the real culprit is a recently buffered store, not what BFAR shows.
- Use **MMFAR only when `CFSR.MMARVALID` (bit 7) is set.**
- Use **SFAR only when `SFSR.SFARVALID` is set.**
- If both an MPU and a bus fault report, decode both - MMFAR/BFAR can point at different things.

## 9. The capture recipe (GDB / LinkServer / J-Link)

At the fault stop:

```gdb
# 1. Are we in a fault, and which one?
p/x $xpsr                       # low 9 bits = ISR_NUMBER
p/x $lr                         # EXC_RETURN -> which stack

# 2. Read the fault status registers (works via memory-mapped SCB)
x/1xw 0xE000ED2C                # HFSR
x/1xw 0xE000ED28                # CFSR
x/1xw 0xE000ED34                # MMFAR
x/1xw 0xE000ED38                # BFAR

# 3. Read the stacked frame from the correct SP.
#    If LR==0xFFFFFFFD use PSP, else MSP:
p/x $psp
p/x $msp
x/8xw $psp                      # (or $msp) -> R0 R1 R2 R3 R12 LR PC xPSR
```

Then map the 7th stacked word (PC) and 6th (LR) to source with `info line *0x<PC>` /
`list *0x<PC>`, or `addr2line`.

You can also let the tooling decode automatically:
- **MCUXpresso IDE**: the **Faults view** auto-appears on a fault (with LinkServer) and shows the
  fault type, the faulting `file:line` and caller, all stacked registers, and HFSR/CFSR/BFAR/MMFAR
  decoded. For non-LinkServer probes you may need to manually pause in the fault handler.
- **MCUXpresso for VS Code**: the Fault Diagnostics view provides the same decode during a
  `mcuxpresso-debug` session.

See `debug-workflow.md` for probe/attach specifics.

## 10. Reading the decoded result - example

```
xPSR   = 0x00000003  -> ISR_NUMBER=3  -> HardFault
LR     = 0xFFFFFFFD  -> frame on PSP
HFSR   = 0x40000000  -> FORCED  (escalated -> read CFSR)
CFSR   = 0x00008200  -> bit 9 PRECISERR + bit 15 BFARVALID (BFSR = 0x82)
                        (0x00000100 would be bit 8, IBUSERR: a bad instruction fetch)
BFAR   = 0x00000000  , BFARVALID set -> access to address 0
stacked PC = 0x000012a4 -> sensor_read() sensor.c:88
```
Diagnosis: precise bus fault dereferencing a NULL pointer at `sensor.c:88`.

Prefer running `scripts/decode_fault.py` (pass the hex register values) to produce this decode
consistently instead of decoding bits by hand.
