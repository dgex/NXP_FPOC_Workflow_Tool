#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""
decode_fault.py - Decode Cortex-M fault status registers into a human-readable diagnosis.

Usage:
    python3 decode_fault.py --hfsr 0x40000000 --cfsr 0x00008200 --bfar 0x00000000
    python3 decode_fault.py --cfsr 0x00010000              # UsageFault UNDEFINSTR
    python3 decode_fault.py --xpsr 0x00000003 --lr 0xFFFFFFFD \
        --cfsr 0x00008200 --bfar 0x0 \
        --stacked 0 0 0 0 0 0x1200 0x12a4 0x81000000

All register values are hex (0x...) or decimal. Only pass the ones you have.
The --stacked option takes the 8 hardware-stacked words in order:
    R0 R1 R2 R3 R12 LR PC xPSR

This mirrors the decode tables in references/fault-registers.md so agents get a
consistent diagnosis instead of hand-decoding bits.
"""
import argparse
import sys

HFSR_BITS = {
    1:  ("VECTTBL", "Bus error reading the vector table -> bad VTOR / vector table missing at reset"),
    30: ("FORCED", "Escalated from a configurable fault -> DECODE CFSR for the real cause"),
    31: ("DEBUGEVT", "Debug event (e.g. BKPT with no debugger attached)"),
}

# MemManage (CFSR bits 0-7)
MMFSR_BITS = {
    0: ("IACCVIOL", "Instruction access violation: executing in XN region or no MPU region covers PC"),
    1: ("DACCVIOL", "Data access violation: read/write to region not permitted (see MMFAR)"),
    3: ("MSTKERR", "Stacking error on exception entry: SP in protected region -> STACK OVERFLOW"),
    4: ("MUNSTKERR", "Unstacking error on exception return: stack corrupted during ISR"),
    5: ("MLSPERR", "Fault during FPU lazy stacking"),
    7: ("MMARVALID", "MMFAR holds a valid faulting address"),
}
# BusFault (CFSR bits 8-15)
BFSR_BITS = {
    8:  ("IBUSERR", "Instruction bus error: fetch from invalid memory (bad branch target)"),
    9:  ("PRECISERR", "Precise data bus error: BFAR is exact when BFARVALID is set "
                    "(often NULL deref / unclocked periph)"),
    10: ("IMPRECISERR", "Imprecise data bus error: buffered write failed later; BFAR NOT reliable"),
    11: ("UNSTKERR", "Bus fault unstacking on return"),
    12: ("STKERR", "Bus fault stacking on entry -> bad SP"),
    13: ("LSPERR", "Bus fault during FPU lazy stacking"),
    15: ("BFARVALID", "BFAR holds a valid faulting address"),
}
# UsageFault (CFSR bits 16-31)
UFSR_BITS = {
    16: ("UNDEFINSTR", "Undefined instruction: jumped to data/garbage or smashed function pointer"),
    17: ("INVSTATE", "Invalid state: Thumb bit clear on a branch target / bad vector LSB"),
    18: ("INVPC", "Invalid PC on exception return: corrupted EXC_RETURN / stack"),
    19: ("NOCP", "No coprocessor: used FPU without enabling CP10/CP11 in CPACR"),
    20: ("STKOF", "Stack overflow (Armv8-M Mainline: M33/M55/M85): "
                  "SP went below PSPLIM/MSPLIM -> STACK OVERFLOW"),
    24: ("UNALIGNED", "Unaligned access (UNALIGN_TRP enabled)"),
    25: ("DIVBYZERO", "Divide by zero (DIV_0_TRP enabled)"),
}
SFSR_BITS = {
    0: ("INVEP", "Invalid entry point: missing SG at a secure gateway"),
    1: ("INVIS", "Invalid integrity signature on unstacking"),
    2: ("INVER", "Invalid exception return"),
    3: ("AUVIOL", "Attribution unit violation: NS access to a secure region"),
    4: ("INVTRAN", "Invalid transition (NS<->S)"),
    5: ("LSPERR", "Lazy FP secure error"),
    6: ("SFARVALID", "SFAR holds a valid faulting address"),
    7: ("LSERR", "Lazy state error"),
}

ISR_NAMES = {3: "HardFault", 4: "MemManage", 5: "BusFault", 6: "UsageFault", 7: "SecureFault"}


def to_int(v):
    if v is None:
        return None
    if isinstance(v, int):
        return v
    return int(v, 16) if str(v).lower().startswith("0x") else int(v)


def reg_value(text):
    """argparse type: a register value in hex (0x...) or decimal."""
    try:
        return to_int(text)
    except ValueError:
        raise argparse.ArgumentTypeError("not a hex (0x...) or decimal number: %r" % text)


def decode_bits(value, table):
    hits = []
    for bit, (name, desc) in sorted(table.items()):
        if value & (1 << bit):
            hits.append((name, desc))
    return hits


def main():
    p = argparse.ArgumentParser(description="Decode Cortex-M fault status registers.")
    p.add_argument("--hfsr", type=reg_value)
    p.add_argument("--cfsr", type=reg_value)
    p.add_argument("--bfar", type=reg_value)
    p.add_argument("--mmfar", type=reg_value)
    p.add_argument("--sfsr", type=reg_value)
    p.add_argument("--sfar", type=reg_value)
    p.add_argument("--xpsr", type=reg_value)
    p.add_argument("--lr", type=reg_value, help="EXC_RETURN in LR at fault entry")
    p.add_argument("--stacked", nargs=8, type=reg_value,
                   metavar=("R0", "R1", "R2", "R3", "R12", "LR", "PC", "xPSR"),
                   help="8 hardware-stacked words in order")
    args = p.parse_args()

    hfsr = to_int(args.hfsr)
    cfsr = to_int(args.cfsr)
    bfar = to_int(args.bfar)
    mmfar = to_int(args.mmfar)
    sfsr = to_int(args.sfsr)
    sfar = to_int(args.sfar)
    xpsr = to_int(args.xpsr)
    lr = to_int(args.lr)

    out = []
    out.append("=== Cortex-M Fault Decode ===")

    if xpsr is not None:
        isr = xpsr & 0x1FF
        if isr == 0:
            out.append("xPSR ISR_NUMBER=0 -> THREAD mode (NOT in a fault handler). "
                       "Treat as a hang/loop, not a hardware fault.")
        else:
            name = ISR_NAMES.get(isr, f"IRQ #{isr - 16}" if isr >= 16 else f"exception {isr}")
            out.append(f"xPSR ISR_NUMBER={isr} -> in {name} handler")

    if lr is not None:
        stack = "PSP" if (lr & (1 << 2)) else "MSP"
        fp = "basic (8-word)" if (lr & (1 << 4)) else "extended FPU (26-word)"
        # The S bit (bit 6) is only meaningful on TrustZone (M33+) cores. On classic
        # cores the standard EXC_RETURN values have the upper bits all-ones, so bit 6
        # reads 1 without implying "secure". Only flag it for non-standard values.
        sec = ""
        standard = lr in (0xFFFFFFF1, 0xFFFFFFF9, 0xFFFFFFFD, 0xFFFFFFE1, 0xFFFFFFE9, 0xFFFFFFED)
        if not standard:
            sec = ", SECURE stack" if (lr & (1 << 6)) else ", non-secure stack"
        out.append(f"LR=0x{lr:08X} (EXC_RETURN) -> stacked frame on {stack}, {fp} frame{sec}")

    if hfsr is not None:
        out.append(f"\nHFSR=0x{hfsr:08X}:")
        hits = decode_bits(hfsr, HFSR_BITS)
        for n, d in hits:
            out.append(f"  - {n}: {d}")
        if any(n == "FORCED" for n, _ in hits) and cfsr is None:
            out.append("  ! FORCED escalation detected but no CFSR supplied -- provide --cfsr for the real cause.")
        if not hits:
            out.append("  (no bits set)")

    if cfsr is not None:
        out.append(f"\nCFSR=0x{cfsr:08X}:")
        mm = decode_bits(cfsr & 0xFF, MMFSR_BITS)
        bf = decode_bits((cfsr >> 8) & 0xFF, {b - 8: v for b, v in BFSR_BITS.items()})
        uf = decode_bits((cfsr >> 16) & 0xFFFF, {b - 16: v for b, v in UFSR_BITS.items()})
        if mm:
            out.append("  MemManage (MMFSR):")
            for n, d in mm:
                out.append(f"    - {n}: {d}")
        if bf:
            out.append("  BusFault (BFSR):")
            for n, d in bf:
                out.append(f"    - {n}: {d}")
        if uf:
            out.append("  UsageFault (UFSR):")
            for n, d in uf:
                out.append(f"    - {n}: {d}")
        if not (mm or bf or uf):
            out.append("  (no configurable-fault bits set)")

    # Address registers with validity gating
    if bfar is not None:
        valid = cfsr is not None and (cfsr & (1 << 15))
        tag = "VALID" if valid else "check BFARVALID -- may be STALE"
        out.append(f"\nBFAR=0x{bfar:08X} ({tag})")
        if valid and bfar < 0x1000:
            out.append("  -> near-NULL address: likely NULL-pointer dereference.")
        if cfsr is not None and (cfsr & (1 << 9)) and not valid:
            out.append("  ! PRECISERR is set but BFARVALID is clear: do not trust BFAR "
                       "(check that CFSR was read unmodified at the fault).")
    if mmfar is not None:
        valid = cfsr is not None and (cfsr & (1 << 7))
        tag = "VALID" if valid else "check MMARVALID -- may be STALE"
        out.append(f"MMFAR=0x{mmfar:08X} ({tag})")
    if sfsr is not None:
        out.append(f"\nSFSR=0x{sfsr:08X}:")
        for n, d in decode_bits(sfsr, SFSR_BITS):
            out.append(f"  - {n}: {d}")
    if sfar is not None:
        valid = sfsr is not None and (sfsr & (1 << 6))
        out.append(f"SFAR=0x{sfar:08X} ({'VALID' if valid else 'check SFARVALID'})")

    if args.stacked:
        r0, r1, r2, r3, r12, slr, pc, spsr = (to_int(x) for x in args.stacked)
        out.append("\nStacked frame:")
        out.append(f"  R0=0x{r0:08X} R1=0x{r1:08X} R2=0x{r2:08X} R3=0x{r3:08X} R12=0x{r12:08X}")
        out.append(f"  LR (caller) =0x{slr:08X}")
        out.append(f"  PC (faulting instruction) =0x{pc:08X}   <-- resolve to file:line")
        out.append(f"  xPSR=0x{spsr:08X}")
        if pc == 0 or slr == 0xFFFFFFFF:
            out.append("  ! Stacked PC=0 / LR=0xFFFFFFFF -> branched through a NULL/garbage "
                       "function pointer (uninitialized callback or smashed stack).")

    out.append("\nNext: resolve the stacked PC (and LR) to file:line via `info line *0x<PC>` / addr2line,")
    out.append("then match the decoded cause against references/common-issues.md.")
    print("\n".join(out))


if __name__ == "__main__":
    sys.exit(main())
