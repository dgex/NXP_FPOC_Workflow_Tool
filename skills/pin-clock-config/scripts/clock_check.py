#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""clock_check.py - compare the clock plan in the manifest with clock_config.c.

The NXP Config Tools write, for every clock configuration, a YAML block into
clock_config.c that lists the output frequencies the tool computed, for
example:

    !!Configuration
    name: BOARD_BootClockPLL150M
    outputs:
    - {id: MAIN_clock.outFreq, value: 150 MHz}

BOARD_InitBootClocks() calls exactly one of these configurations; that is the
one that runs at boot. This script finds it, reads its outputs and compares
them with the structured targets of the manifest (board_map.clock_map entries
that carry `target` and/or `config`, see migration_manifest.schema.json).

What this proves, and what it does not: the values are the ones the Config
Tools computed, so a pass means "the generated file claims the requested
frequencies". It does not recompute PLL arithmetic from register writes and it
cannot catch a wrong crystal value entered in the tool. The runtime check on a
board is a separate step.

A file whose layout is not understood fails loudly (CLOCK_YAML_UNPARSEABLE);
it never passes silently. A manifest without structured targets passes with
the warning CLOCK_NO_TARGETS (nothing to compare).

Usage:
    clock_check.py --config-dir DIR --manifest migration_manifest.json

DIR holds clock_config.c and, optionally, clock_config.h.

Output: KEY=VALUE lines, then ERROR[CODE] / WARN[CODE] lines, then
RESULT=pass|fail. Exit 0 pass, 1 fail, 2 usage.

Codes: CLOCK_TARGET_INVALID, CLOCK_FILE_MISSING, CLOCK_INIT_NOT_FOUND,
CLOCK_INIT_AMBIGUOUS, CLOCK_YAML_UNPARSEABLE, CLOCK_TARGET_MISSING,
CLOCK_FREQ_MISMATCH, CLOCK_BOOT_CONFIG_MISMATCH, CLOCK_HEADER_MISMATCH
(errors); CLOCK_NO_TARGETS, CLOCK_HEADER_CORE_MISSING,
CLOCK_DEFAULT_INIT_MISMATCH, CLOCK_OUTPUT_UNREADABLE (warnings;
CLOCK_INIT_AMBIGUOUS is a warning when the file marks which call is the default).
"""

import argparse
import json
import re
import sys
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

BOOT_PREFIX = "BOARD_BootClock"
_UNITS = {"HZ": Decimal(1), "KHZ": Decimal(1000), "MHZ": Decimal(1000000),
          "GHZ": Decimal(1000000000)}
_NUM = r"[0-9]*\.?[0-9]+(?:[eE][+-]?[0-9]+)?"
_VALUE_RE = re.compile(r"^(%s)(?:\s*/\s*(%s))?\s*([A-Za-z]*)$" % (_NUM, _NUM))
_OUTPUT_LINE = re.compile(
    r"^-\s*\{\s*id:\s*(?P<id>[^,}]+?)\s*,\s*value:\s*(?P<value>[^,}]*?)\s*(?:,[^}]*)?\}\s*$")
_KEY_LINE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*):\s*(.*)$")


# ---------------------------------------------------------------- numbers
def parse_freq(text: str) -> Optional[Decimal]:
    """'37.5 MHz' -> Decimal Hz. None when the text is not a frequency.

    Fractions such as '4246732800/345600007 MHz' (the Config Tools write
    exact ratios for PLL outputs) are read as numerator / denominator. A bare
    number is accepted only when it is 0 (an unused output).
    """
    match = _VALUE_RE.match(text.strip().strip("'\""))
    if not match:
        return None
    try:
        number = Decimal(match.group(1))
        if match.group(2) is not None:
            denominator = Decimal(match.group(2))
            if denominator == 0:
                return None
            number = number / denominator
    except InvalidOperation:
        return None
    unit = match.group(3).upper()
    if unit == "":
        return Decimal(0) if number == 0 else None
    mult = _UNITS.get(unit)
    if mult is None:
        return None
    return number * mult


def _trim(value: Decimal) -> str:
    return format(value.normalize(), "f")


def fmt_hz(hz: Decimal) -> str:
    """Decimal Hz -> '150 MHz', '37.5 MHz', '32 kHz', '0 Hz'."""
    for unit, mult in (("GHz", 10 ** 9), ("MHz", 10 ** 6), ("kHz", 10 ** 3)):
        if hz >= mult:
            return "%s %s" % (_trim(hz / mult), unit)
    return "%s Hz" % _trim(hz)


def _within(found: Decimal, wanted: Decimal, tol_pct: Decimal) -> bool:
    return abs(found - wanted) <= wanted * tol_pct / Decimal(100)


def _norm_id(text: str) -> str:
    text = text.strip()
    return text[:-len(".outFreq")] if text.endswith(".outFreq") else text


def _short_config(name: str) -> str:
    return name[len(BOOT_PREFIX):] if name.startswith(BOOT_PREFIX) else name


# ---------------------------------------------------------------- manifest
def extract_expectations(manifest: Any) -> Tuple[List[Dict[str, Any]], List[Dict[str, str]]]:
    """Read the structured clock entries of a manifest.

    Returns (expectations, problems). An expectation is
    {where, id, hz, tol_pct, core, config}; id and hz are None for an entry
    that only names the expected boot configuration. problems is a list of
    {code, message} for entries that carry a target the checker cannot use.
    """
    expectations: List[Dict[str, Any]] = []
    problems: List[Dict[str, str]] = []
    board_map = manifest.get("board_map") if isinstance(manifest, dict) else None
    clock_map = board_map.get("clock_map") if isinstance(board_map, dict) else None
    if not isinstance(clock_map, list):
        return expectations, problems
    for index, entry in enumerate(clock_map):
        if not isinstance(entry, dict):
            continue
        where = "board_map.clock_map[%d]" % index
        config = entry.get("config")
        if config is not None and not (isinstance(config, str) and config.strip()):
            problems.append({"code": "CLOCK_TARGET_INVALID",
                             "message": "%s: 'config' must be a non-empty string" % where})
            config = None
        if isinstance(config, str) and config.strip().lower() == "any":
            config = None
        target = entry.get("target")
        if target is None:
            if config:
                expectations.append({"where": where, "id": None, "hz": None,
                                     "tol_pct": Decimal(1), "core": False,
                                     "config": config.strip()})
            continue
        bad = None
        if not isinstance(target, dict):
            bad = "'target' must be an object"
        else:
            tid = target.get("id")
            hz = target.get("hz")
            tol = target.get("tol_pct", 1)
            core = target.get("core", False)
            if not (isinstance(tid, str) and tid.strip()):
                bad = "'target.id' must be a non-empty string"
            elif isinstance(hz, bool) or not isinstance(hz, (int, float)) or hz <= 0:
                bad = "'target.hz' must be a number greater than 0"
            elif isinstance(tol, bool) or not isinstance(tol, (int, float)) or tol < 0:
                bad = "'target.tol_pct' must be a number of 0 or more"
            elif not isinstance(core, bool):
                bad = "'target.core' must be true or false"
        if bad:
            problems.append({"code": "CLOCK_TARGET_INVALID",
                             "message": "%s: %s" % (where, bad)})
            continue
        expectations.append({"where": where, "id": _norm_id(target["id"]),
                             "hz": Decimal(str(target["hz"])),
                             "tol_pct": Decimal(str(target.get("tol_pct", 1))),
                             "core": bool(target.get("core", False)),
                             "config": config.strip() if config else None})
    return expectations, problems


# ---------------------------------------------------------------- C file
def strip_c_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", " ", text, flags=re.S)
    return re.sub(r"//[^\n]*", " ", text)


def parse_clock_c(text: str) -> Dict[str, Any]:
    """Parse the Config Tools YAML blocks of clock_config.c.

    Returns {processor, package, board, configs, truncated} where configs maps
    a configuration name to {outputs: {id: Decimal Hz}, bad: [(id or None,
    raw line)], default_init: bool}.
    """
    out: Dict[str, Any] = {"processor": None, "package": None, "board": None,
                           "configs": {}, "truncated": []}
    for key, field in (("processor", "processor"), ("package_id", "package"),
                       ("board", "board")):
        match = re.search(r"^%s:\s*(\S+)" % key, text, re.M)
        if match:
            out[field] = match.group(1)
    cur: Optional[Dict[str, Any]] = None
    section = None
    for raw in text.splitlines():
        line = raw.strip()
        if line.startswith("!!Configuration"):
            if cur is not None:
                out["truncated"].append(cur["name"] or "?")
            cur = {"name": None, "outputs": {}, "bad": [], "default_init": False}
            section = None
            continue
        if cur is None:
            continue
        if "BE CAREFUL" in line:
            if cur["name"]:
                out["configs"][cur["name"]] = cur
            else:
                out["truncated"].append("?")
            cur = None
            section = None
            continue
        key_match = None if line.startswith("-") else _KEY_LINE.match(line)
        if key_match:
            key, rest = key_match.group(1), key_match.group(2).strip()
            if key == "name" and cur["name"] is None:
                cur["name"] = rest
            elif key == "called_from_default_init":
                cur["default_init"] = rest.lower() == "true"
            elif rest == "":
                section = key
            continue
        if section == "outputs" and line.startswith("-"):
            match = _OUTPUT_LINE.match(line)
            hz = parse_freq(match.group("value")) if match else None
            if match and hz is not None:
                cur["outputs"][_norm_id(match.group("id"))] = hz
            else:
                cur["bad"].append((_norm_id(match.group("id")) if match else None, line))
    if cur is not None:
        out["truncated"].append(cur["name"] or "?")
    return out


def find_boot_calls(c_text: str) -> Optional[List[str]]:
    """Configurations called by BOARD_InitBootClocks(); None when it is not defined."""
    code = strip_c_comments(c_text)
    match = re.search(r"\bvoid\s+BOARD_InitBootClocks\s*\(\s*(?:void)?\s*\)\s*\{", code)
    if not match:
        return None
    depth = 1
    pos = match.end()
    while pos < len(code) and depth:
        if code[pos] == "{":
            depth += 1
        elif code[pos] == "}":
            depth -= 1
        pos += 1
    body = code[match.end():pos]
    calls: List[str] = []
    for name in re.findall(r"\b(BOARD_BootClock\w+)\s*\(", body):
        if name not in calls:
            calls.append(name)
    return calls


def header_core_clocks(h_text: str, config: str) -> List[Decimal]:
    """Values of BOARD_BOOTCLOCK<NAME>_CORE_CLOCK defined in clock_config.h."""
    short = re.escape(_short_config(config).upper())
    pattern = r"#\s*define\s+BOARD_BOOTCLOCK%s_CORE_CLOCK\s+(\d+)[uUlL]*" % short
    return [Decimal(v) for v in re.findall(pattern, strip_c_comments(h_text))]


# ---------------------------------------------------------------- check
def _meeting(configs: Dict[str, Any], exp: Dict[str, Any]) -> List[str]:
    return [name for name, cfg in configs.items()
            if exp["id"] in cfg["outputs"]
            and _within(cfg["outputs"][exp["id"]], exp["hz"], exp["tol_pct"])]


def summary_lines(configs: Dict[str, Any], ids: List[str]) -> List[str]:
    """One line per configuration with the values of the requested ids."""
    lines = []
    for name, cfg in configs.items():
        parts = ["%s=%s" % (i, fmt_hz(cfg["outputs"][i])) if i in cfg["outputs"]
                 else "%s=n/a" % i for i in ids]
        lines.append("%s: %s" % (name, ", ".join(parts)))
    return lines


def check_clock_files(c_text: str, h_text: Optional[str],
                      expectations: List[Dict[str, Any]],
                      problems: Optional[List[Dict[str, str]]] = None) -> Dict[str, Any]:
    """Compare clock_config.c (and .h) with the manifest expectations.

    Returns {errors, warnings, boot_config, processor, targets_checked,
    targets_failed, results, configurations}.
    """
    errors: List[Dict[str, str]] = list(problems or [])
    warnings: List[Dict[str, str]] = []
    report: Dict[str, Any] = {"errors": errors, "warnings": warnings,
                              "boot_config": None, "processor": None,
                              "targets_checked": 0, "targets_failed": 0,
                              "results": [], "configurations": {}}
    if not expectations:
        if not errors:
            warnings.append({"code": "CLOCK_NO_TARGETS", "message":
                             "the manifest has no structured clock targets "
                             "(board_map.clock_map[*].target / .config); nothing was compared"})
        return report

    parsed = parse_clock_c(c_text)
    report["processor"] = parsed["processor"]
    configs = parsed["configs"]
    report["configurations"] = {n: {k: str(v) for k, v in c["outputs"].items()}
                                for n, c in configs.items()}
    if not configs:
        errors.append({"code": "CLOCK_YAML_UNPARSEABLE", "message":
                       "no '!!Configuration' YAML block with outputs was found in clock_config.c; "
                       "this layout is not understood, so nothing can be checked "
                       "(hand-edited or not generated by the Config Tools?)"})
        return report
    for name in parsed["truncated"]:
        errors.append({"code": "CLOCK_YAML_UNPARSEABLE", "message":
                       "the YAML block of configuration '%s' is not terminated" % name})

    calls = find_boot_calls(c_text)
    boot = None
    if calls is None:
        errors.append({"code": "CLOCK_INIT_NOT_FOUND", "message":
                       "BOARD_InitBootClocks() is not defined in clock_config.c"})
    elif not calls:
        errors.append({"code": "CLOCK_INIT_NOT_FOUND", "message":
                       "BOARD_InitBootClocks() does not call any BOARD_BootClock* configuration"})
    elif len(calls) == 1:
        boot = calls[0]
    else:
        flagged = [n for n in calls if n in configs and configs[n]["default_init"]]
        if len(flagged) == 1:
            boot = flagged[0]
            warnings.append({"code": "CLOCK_INIT_AMBIGUOUS", "message":
                             "BOARD_InitBootClocks() calls several configurations (%s); "
                             "'%s' was taken because it is marked called_from_default_init"
                             % (", ".join(calls), boot)})
        else:
            errors.append({"code": "CLOCK_INIT_AMBIGUOUS", "message":
                           "BOARD_InitBootClocks() calls several configurations (%s) and "
                           "none is marked called_from_default_init" % ", ".join(calls)})
    if boot is None:
        return report
    report["boot_config"] = boot
    if boot not in configs:
        errors.append({"code": "CLOCK_YAML_UNPARSEABLE", "message":
                       "the boot configuration '%s' has no YAML block in clock_config.c "
                       "(blocks found: %s)" % (boot, ", ".join(configs) or "none")})
        return report
    flagged_all = [n for n, c in configs.items() if c["default_init"]]
    if flagged_all and boot not in flagged_all:
        warnings.append({"code": "CLOCK_DEFAULT_INIT_MISMATCH", "message":
                         "BOARD_InitBootClocks() calls '%s' but the file marks %s as "
                         "called_from_default_init" % (boot, ", ".join(flagged_all))})
    cfg = configs[boot]
    bad_ids = {bad_id for bad_id, _line in cfg["bad"] if bad_id}
    unrelated = [line for bad_id, line in cfg["bad"]
                 if not bad_id or not any(e["id"] == bad_id for e in expectations)]
    if unrelated:
        warnings.append({"code": "CLOCK_OUTPUT_UNREADABLE", "message":
                         "%d output line(s) of '%s' could not be read and were ignored "
                         "(no target uses them), for example: %s"
                         % (len(unrelated), boot, unrelated[0])})

    # Expected boot configuration (entries with a config field).
    wanted_cfgs = sorted({e["config"] for e in expectations if e["config"]})
    for wanted in wanted_cfgs:
        if _short_config(wanted).lower() != _short_config(boot).lower():
            errors.append({"code": "CLOCK_BOOT_CONFIG_MISMATCH", "message":
                           "the manifest expects boot configuration '%s' but "
                           "BOARD_InitBootClocks() calls '%s' (configurations in the file: %s)"
                           % (wanted, boot, ", ".join(configs))})

    header_values = header_core_clocks(h_text, boot) if h_text is not None else None
    for exp in expectations:
        if exp["id"] is None:
            continue
        report["targets_checked"] += 1
        found = cfg["outputs"].get(exp["id"])
        row = {"id": exp["id"], "wanted_hz": str(exp["hz"]),
               "found_hz": None if found is None else str(found), "ok": False}
        report["results"].append(row)
        if found is None and exp["id"] in bad_ids:
            report["targets_failed"] += 1
            raw = next(line for bad_id, line in cfg["bad"] if bad_id == exp["id"])
            errors.append({"code": "CLOCK_YAML_UNPARSEABLE", "message":
                           "%s: the line for output '%s' in boot configuration '%s' could not "
                           "be read: %s" % (exp["where"], exp["id"], boot, raw)})
            continue
        if found is None:
            report["targets_failed"] += 1
            errors.append({"code": "CLOCK_TARGET_MISSING", "message":
                           "%s: output '%s' is not listed in boot configuration '%s' "
                           "(available: %s)" % (exp["where"], exp["id"], boot,
                                                 ", ".join(sorted(cfg["outputs"])) or "none")})
            continue
        if not _within(found, exp["hz"], exp["tol_pct"]):
            report["targets_failed"] += 1
            others = _meeting(configs, exp)
            hint = ("; configurations that reach it: %s" % ", ".join(others)) if others else \
                   "; no configuration in the file reaches it"
            errors.append({"code": "CLOCK_FREQ_MISMATCH", "message":
                           "%s: '%s' is %s in boot configuration '%s' but the manifest wants %s "
                           "(+/- %s%%)%s" % (exp["where"], exp["id"], fmt_hz(found), boot,
                                             fmt_hz(exp["hz"]), _trim(exp["tol_pct"]), hint)})
            continue
        row["ok"] = True
        if exp["core"]:
            if header_values is None:
                warnings.append({"code": "CLOCK_HEADER_CORE_MISSING", "message":
                                 "%s: clock_config.h was not found, the core clock define "
                                 "was not checked" % exp["where"]})
            elif not header_values:
                warnings.append({"code": "CLOCK_HEADER_CORE_MISSING", "message":
                                 "%s: clock_config.h defines no BOARD_BOOTCLOCK%s_CORE_CLOCK, "
                                 "the core clock define was not checked"
                                 % (exp["where"], _short_config(boot).upper())})
            elif not any(_within(v, exp["hz"], exp["tol_pct"]) for v in header_values):
                row["ok"] = False
                report["targets_failed"] += 1
                errors.append({"code": "CLOCK_HEADER_MISMATCH", "message":
                               "%s: BOARD_BOOTCLOCK%s_CORE_CLOCK in clock_config.h is %s "
                               "but the manifest wants %s"
                               % (exp["where"], _short_config(boot).upper(),
                                  ", ".join(fmt_hz(v) for v in header_values),
                                  fmt_hz(exp["hz"]))})
    return report


def check_files(config_dir: str, manifest: Any) -> Dict[str, Any]:
    """Convenience wrapper: read clock_config.c/.h from config_dir and check."""
    expectations, problems = extract_expectations(manifest)
    base = Path(config_dir)
    c_path = base / "clock_config.c"
    h_path = base / "clock_config.h"
    if expectations and not c_path.is_file():
        report = check_clock_files("", None, [], problems)
        report["warnings"] = []
        report["errors"].append({"code": "CLOCK_FILE_MISSING", "message":
                                 "clock_config.c not found in %s" % base})
        return report
    c_text = c_path.read_text(encoding="utf-8", errors="replace") if c_path.is_file() else ""
    h_text = h_path.read_text(encoding="utf-8", errors="replace") if h_path.is_file() else None
    return check_clock_files(c_text, h_text, expectations, problems)


def failure_hint(report: Dict[str, Any], expectations: List[Dict[str, Any]]) -> str:
    """Text for a failed run: every configuration with the values of the target ids."""
    ids = [e["id"] for e in expectations if e["id"]]
    lines = summary_lines({n: {"outputs": {k: Decimal(v) for k, v in o.items()}}
                           for n, o in report.get("configurations", {}).items()}, ids)
    return "; ".join(lines)


# ---------------------------------------------------------------- CLI
def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(
        description="Compare the manifest clock targets with the generated clock_config.c.")
    parser.add_argument("--config-dir", required=True,
                        help="Folder that holds clock_config.c (and clock_config.h).")
    parser.add_argument("--manifest", required=True, help="migration_manifest.json")
    args = parser.parse_args(argv)

    try:
        manifest = json.loads(Path(args.manifest).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        print("USAGE_ERROR=cannot read manifest %s: %s" % (args.manifest, exc))
        print("RESULT=fail")
        return 2
    if not Path(args.config_dir).is_dir():
        print("USAGE_ERROR=config dir not found: %s" % args.config_dir)
        print("RESULT=fail")
        return 2

    report = check_files(args.config_dir, manifest)
    errors, warnings = report["errors"], report["warnings"]
    print("CONFIG_DIR=%s" % args.config_dir)
    print("PROCESSOR=%s" % (report["processor"] or "unknown"))
    print("BOOT_CONFIG=%s" % (report["boot_config"] or "unknown"))
    print("CONFIGURATIONS=%d" % len(report["configurations"]))
    print("TARGETS_CHECKED=%d" % report["targets_checked"])
    print("TARGETS_FAILED=%d" % report["targets_failed"])
    for row in report["results"]:
        print("TARGET[%s]=%s wanted=%s found=%s" % (
            row["id"], "ok" if row["ok"] else "fail", row["wanted_hz"], row["found_hz"]))
    print("CLOCK_ERRORS=%d" % len(errors))
    print("CLOCK_WARNINGS=%d" % len(warnings))
    for item in errors:
        print("ERROR[%s]: %s" % (item["code"], item["message"]))
    for item in warnings:
        print("WARN[%s]: %s" % (item["code"], item["message"]))
    print("RESULT=%s" % ("fail" if errors else "pass"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
