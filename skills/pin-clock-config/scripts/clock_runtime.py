#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""clock_runtime.py - check the core clock on a running board against the manifest.

clock_check.py compares the manifest with the generated clock_config.c (what
the Config Tools claim). This script closes the loop on hardware: after the
firmware has run BOARD_InitBootClocks(), the CMSIS variable SystemCoreClock
holds the core frequency that the clock code set. Reading it back over the
debug probe shows what the board really runs at.

Scope, so nobody over-reads a pass: SystemCoreClock is written by the
firmware, so a pass proves the firmware ended up with the planned core
frequency. It does not measure the oscillator. A wrong crystal on the board is
not seen. A SystemCoreClock that still holds the reset default (the program
was halted before the clock init ran) shows up as a mismatch.

Two steps, so that the probe work stays with the agent (jlink MCP):

  clock_runtime.py addr --elf FILE [--symbol SystemCoreClock]
      Find the address of the variable in the ELF symbol table.
      Output: SYMBOL=, SYMBOL_ADDR=0x........, SYMBOL_SIZE=.
      The agent then reads 4 bytes there (jlink read_memory, or GDB x/4xb).

  clock_runtime.py compare --manifest FILE (--hex "80 D1 F0 08" | --word 0x08F0D180
                           | --hz N) [--elf FILE] [--out DIR]
      Compare the value with the manifest target that has core:true
      (board_map.clock_map[].target, see migration_manifest.schema.json).
      --hex is the 4 bytes as read from memory (little endian), --word the
      32 bit value, --hz the value in Hz.
      Output: RUNTIME_CORE_HZ=, WANTED_HZ=, TOL_PCT=, then ERROR[...] and
      WARN[...] lines, then RESULT=pass|fail|skip.
      When a board-migrator journal exists in --out (default ./output) a
      script-only `clock.runtime` event is recorded; never an error if not.

Exit codes: 0 pass or skip, 1 fail or error, 2 usage.

Codes: CLOCK_RUNTIME_NOT_ELF, CLOCK_RUNTIME_ELF_UNREADABLE,
CLOCK_RUNTIME_STRIPPED, CLOCK_RUNTIME_SYMBOL_MISSING, CLOCK_RUNTIME_MISMATCH,
CLOCK_RUNTIME_VALUE_INVALID (errors); CLOCK_RUNTIME_NO_CORE_TARGET,
CLOCK_RUNTIME_MULTIPLE_CORE (warnings).

Standard library only. Python 3.8+.
"""

import argparse
import hashlib
import json
import os
import re
import struct
import sys
from decimal import Decimal
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import clock_check  # noqa: E402

DEFAULT_SYMBOL = "SystemCoreClock"
SHT_SYMTAB = 2


# ------------------------------------------------------------------- ELF
class ElfError(Exception):
    def __init__(self, code: str, message: str):
        Exception.__init__(self, message)
        self.code = code
        self.message = message


def read_symbols(data: bytes) -> List[Tuple[str, int, int]]:
    """All (name, value, size) entries of the .symtab of a 32 bit little endian ELF."""
    if len(data) < 52 or data[:4] != b"\x7fELF":
        raise ElfError("CLOCK_RUNTIME_NOT_ELF", "the file is not an ELF file")
    if data[4] != 1 or data[5] != 1:
        raise ElfError("CLOCK_RUNTIME_NOT_ELF",
                       "only 32 bit little endian ELF files are supported (Cortex-M)")
    try:
        shoff, = struct.unpack_from("<I", data, 0x20)
        shentsize, shnum = struct.unpack_from("<HH", data, 0x2E)
        sections = []
        for i in range(shnum):
            base = shoff + i * shentsize
            sections.append(struct.unpack_from("<10I", data, base))
        symtab = None
        for sec in sections:
            if sec[1] == SHT_SYMTAB:
                symtab = sec
                break
        if symtab is None:
            raise ElfError("CLOCK_RUNTIME_STRIPPED",
                           "the ELF has no symbol table (stripped); build with symbols")
        strsec = sections[symtab[6]]
        strtab = data[strsec[4]:strsec[4] + strsec[5]]
        entsize = symtab[9] or 16
        out = []
        for off in range(symtab[4], symtab[4] + symtab[5], entsize):
            st_name, st_value, st_size = struct.unpack_from("<III", data, off)
            end = strtab.find(b"\x00", st_name)
            if end < 0:
                continue
            name = strtab[st_name:end].decode("ascii", "replace")
            if name:
                out.append((name, st_value, st_size))
        return out
    except (struct.error, IndexError):
        raise ElfError("CLOCK_RUNTIME_ELF_UNREADABLE", "the ELF file is damaged or truncated")


def find_symbol(symbols: List[Tuple[str, int, int]], name: str) -> Optional[Tuple[int, int]]:
    for sym_name, value, size in symbols:
        if sym_name == name:
            return value, size
    return None


def file_sha256(path: str) -> Optional[str]:
    try:
        with open(path, "rb") as fh:
            return hashlib.sha256(fh.read()).hexdigest()
    except OSError:
        return None


# ------------------------------------------------------------------ value
def parse_hex_bytes(text: str) -> Optional[int]:
    """'80 D1 F0 08' (also '0x80, 0xd1, ...') -> 0x08F0D180. None if not 4 bytes."""
    tokens = [t for t in re.split(r"[\s,]+", text.strip()) if t]
    if len(tokens) != 4:
        return None
    value = 0
    for index, tok in enumerate(tokens):
        tok = tok[2:] if tok.lower().startswith("0x") else tok
        if not re.match(r"^[0-9a-fA-F]{1,2}$", tok):
            return None
        value |= int(tok, 16) << (8 * index)
    return value


def parse_word(text: str) -> Optional[int]:
    raw = text.strip()
    try:
        value = int(raw, 16) if raw.lower().startswith("0x") else int(raw, 10)
    except ValueError:
        return None
    return value if 0 <= value <= 0xFFFFFFFF else None


# ----------------------------------------------------------------- compare
def core_targets(manifest: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    expectations, problems = clock_check.extract_expectations(manifest)
    return [e for e in expectations if e["core"] and e["hz"] is not None], problems


def compare_core(manifest: Any, found_hz: int) -> Dict[str, Any]:
    """Compare found_hz with the core target of the manifest. Returns a report dict."""
    targets, problems = core_targets(manifest)
    report: Dict[str, Any] = {"result": "skip", "errors": [], "warnings": [],
                              "found_hz": found_hz, "wanted_hz": None, "tol_pct": None}
    for item in problems:
        report["warnings"].append(item)
    if not targets:
        report["warnings"].append({"code": "CLOCK_RUNTIME_NO_CORE_TARGET", "message":
                                   "no clock_map target has core:true; nothing to compare "
                                   "(mark the core clock target in the manifest to enable this check)"})
        return report
    if len(targets) > 1:
        report["warnings"].append({"code": "CLOCK_RUNTIME_MULTIPLE_CORE", "message":
                                   "%d targets have core:true; using the first (%s)"
                                   % (len(targets), targets[0]["where"])})
    target = targets[0]
    wanted, tol = target["hz"], target["tol_pct"]
    report["wanted_hz"] = int(wanted)
    report["tol_pct"] = str(tol)
    if clock_check._within(Decimal(found_hz), wanted, tol):
        report["result"] = "pass"
    else:
        report["result"] = "fail"
        hint = ""
        if found_hz == 0:
            hint = (" SystemCoreClock is 0: the clock code never ran (halted before main, "
                    "or BOARD_InitBootClocks is not called).")
        report["errors"].append({"code": "CLOCK_RUNTIME_MISMATCH", "message":
                                 "board runs the core at %s, the manifest wants %s (+/- %s %%).%s"
                                 " Fix it in the clock layer (clock_config.c), not in the application."
                                 % (clock_check.fmt_hz(Decimal(found_hz)),
                                    clock_check.fmt_hz(wanted), tol, hint)})
    return report


# ----------------------------------------------------------------- journal
def find_journal_module():
    scripts = os.path.normpath(os.path.join(HERE, "..", "..", "board-migrator", "scripts"))
    if not os.path.isfile(os.path.join(scripts, "journal.py")):
        return None
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import journal  # noqa
    except Exception:
        return None
    return journal


def journal_event(out: str, payload: Dict[str, Any]) -> bool:
    """Record a script-only clock.runtime event if a journal exists. Never raises."""
    try:
        module = find_journal_module()
        if module is None:
            return False
        jr = module.Journal(out)
        if not jr.exists():
            return False
        jr.append("clock.runtime", "7", payload, src="script")
        return True
    except Exception as exc:
        print("WARN: clock.runtime not journaled: %s" % exc, file=sys.stderr)
        return False


# ---------------------------------------------------------------- commands
def cmd_addr(args: argparse.Namespace) -> int:
    try:
        with open(args.elf, "rb") as fh:
            data = fh.read()
    except OSError as exc:
        print("USAGE_ERROR=cannot read ELF %s: %s" % (args.elf, exc))
        return 2
    try:
        found = find_symbol(read_symbols(data), args.symbol)
    except ElfError as exc:
        print("ERROR[%s]: %s" % (exc.code, exc.message))
        print("RESULT=fail")
        return 1
    if found is None:
        print("ERROR[CLOCK_RUNTIME_SYMBOL_MISSING]: symbol %s is not in %s "
              "(the CMSIS startup code defines SystemCoreClock; check the image)"
              % (args.symbol, args.elf))
        print("RESULT=fail")
        return 1
    print("SYMBOL=%s" % args.symbol)
    print("SYMBOL_ADDR=0x%08x" % found[0])
    print("SYMBOL_SIZE=%d" % found[1])
    print("RESULT=pass")
    return 0


def cmd_compare(args: argparse.Namespace) -> int:
    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("USAGE_ERROR=cannot read manifest %s: %s" % (args.manifest, exc))
        print("RESULT=fail")
        return 2
    given = [x for x in (args.hex, args.word, args.hz) if x is not None]
    if len(given) != 1:
        print("USAGE_ERROR=give exactly one of --hex, --word, --hz")
        return 2
    if args.hex is not None:
        found = parse_hex_bytes(args.hex)
    elif args.word is not None:
        found = parse_word(args.word)
    else:
        found = args.hz if 0 <= args.hz <= 0xFFFFFFFF else None
    if found is None:
        print("ERROR[CLOCK_RUNTIME_VALUE_INVALID]: the value is not a 32 bit number "
              "(--hex needs exactly 4 bytes, for example \"80 D1 F0 08\")")
        print("RESULT=fail")
        return 1

    report = compare_core(manifest, found)
    print("RUNTIME_CORE_HZ=%d" % found)
    print("WANTED_HZ=%s" % (report["wanted_hz"] if report["wanted_hz"] is not None else "none"))
    if report["tol_pct"] is not None:
        print("TOL_PCT=%s" % report["tol_pct"])
    for item in report["errors"]:
        print("ERROR[%s]: %s" % (item["code"], item["message"]))
    for item in report["warnings"]:
        print("WARN[%s]: %s" % (item["code"], item["message"]))
    print("RESULT=%s" % report["result"])

    payload = {"result": report["result"], "wanted_hz": report["wanted_hz"],
               "found_hz": found}
    if args.elf:
        digest = file_sha256(args.elf)
        if digest:
            payload["elf_sha256"] = digest
    journal_event(args.out, payload)
    return 1 if report["errors"] else 0


# -------------------------------------------------------------------- main
def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(description="Runtime core clock check against the manifest.")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("addr", help="address of SystemCoreClock in an ELF")
    p.add_argument("--elf", required=True)
    p.add_argument("--symbol", default=DEFAULT_SYMBOL)
    p.set_defaults(fn=cmd_addr)

    p = sub.add_parser("compare", help="compare the value read from the board")
    p.add_argument("--manifest", required=True)
    p.add_argument("--hex", default=None, help="4 bytes as read, little endian, e.g. '80 D1 F0 08'")
    p.add_argument("--word", default=None, help="32 bit value, e.g. 0x08F0D180")
    p.add_argument("--hz", type=int, default=None, help="value in Hz")
    p.add_argument("--elf", default=None, help="the image that ran (its hash goes into the journal)")
    p.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"),
                   help="the ./output folder of the run (for the journal)")
    p.set_defaults(fn=cmd_compare)
    return ap


def main(argv: Optional[List[str]] = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
