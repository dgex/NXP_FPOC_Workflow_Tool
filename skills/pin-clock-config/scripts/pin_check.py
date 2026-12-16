#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""pin_check.py - compare what was requested with what Config Tools generated.

Config Tools drops a request it cannot honor and prints no diagnostic (verified:
an IP that does not exist on the pin, a pin that does not exist). This script
reads the generated pin_mux.c and reports every requested pin that is missing,
so a partial result is always visible.

Checks (all deterministic, stdlib only):

  1. pin_info vs pin_mux.c: every requested (ip, pin) must appear in the
     `pin_list` YAML block that Config Tools writes into pin_mux.c, on the
     requested pin, with a peripheral that belongs to the requested IP, and,
     when `signal` is given as a list of names, a matching signal. A pin that
     the tool generated but nobody requested is reported as a warning.
  2. manifest pin_map vs pin_info (optional, --manifest): every pin named in
     `board_map.pin_map[*].to_pin` must be requested in pin_info. A pin that is
     in pin_info but not in the manifest is a warning. Net rows whose to_pin
     is not a pin name (for example 'n/a (...)') are ignored.

Usage:
    pin_check.py --pin-info pin_info.json --pin-mux pin_mux.c [--manifest FILE]

Output: KEY=VALUE lines, then ERROR[CODE] / WARN[CODE] lines, then
RESULT=pass|fail. Exit 0 pass, 1 fail, 2 usage.
"""

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pin_data  # noqa: E402

_YAML_LINE = re.compile(
    r"-\s*\{\s*pin_num:\s*(?P<pin_num>[^,]+),\s*peripheral:\s*(?P<peripheral>[^,]+),"
    r"\s*signal:\s*(?P<signal>'[^']*'|[^,]+),\s*pin_signal:\s*(?P<pin_signal>[^,}]+)"
)
_PIN_TOKEN = re.compile(r"[A-Za-z][A-Za-z0-9]*_[A-Za-z0-9_]*\d|PT[A-Z]\d+|P\d+_\d+|PIO\d+_\d+")


def parse_pin_mux(text: str) -> List[Dict[str, str]]:
    """Parse the Config Tools YAML pin_list of every function in pin_mux.c."""
    entries: List[Dict[str, str]] = []
    in_list = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("- pin_list:"):
            in_list = True
            continue
        if in_list:
            match = _YAML_LINE.search(stripped)
            if match:
                signal = match.group("signal").strip()
                if len(signal) >= 2 and signal[0] == "'" and signal[-1] == "'":
                    signal = signal[1:-1]
                pin_signal = match.group("pin_signal").strip()
                entries.append({
                    "pin_num": match.group("pin_num").strip(),
                    "peripheral": match.group("peripheral").strip(),
                    "signal": signal,
                    "pin_signal": pin_signal,
                    "pin": pin_data.pin_name(pin_signal),
                })
                continue
            if stripped.startswith("*") or stripped.startswith("/*"):
                in_list = False
    return entries


def _signal_names(signal: Any) -> List[str]:
    """signal in pin_info is documentation text unless it is a list of names."""
    if isinstance(signal, list):
        return [str(s).strip() for s in signal if str(s).strip()]
    return []


def check_pin_info(pin_info: List[Dict[str, Any]], generated: List[Dict[str, str]]
                   ) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    by_pin: Dict[str, List[Dict[str, str]]] = {}
    for entry in generated:
        for segment in pin_data.pin_segments(entry["pin_signal"]) or [entry["pin"]]:
            by_pin.setdefault(segment, []).append(entry)

    requested = set()
    for item in pin_info:
        if not isinstance(item, dict):
            continue
        ip = item.get("ip") if isinstance(item.get("ip"), str) else ""
        for pin in item.get("pins") or []:
            if not isinstance(pin, str) or not ip:
                continue
            requested.add(pin)
            hits = by_pin.get(pin, [])
            if not hits:
                errors.append({
                    "code": "REQUESTED_PIN_MISSING",
                    "message": "Requested pin %s (ip %s) is not in the generated pin_mux.c" % (pin, ip),
                })
                continue
            ok_hits = [h for h in hits if ip.upper() in h["peripheral"].upper()]
            if not ok_hits:
                errors.append({
                    "code": "WRONG_PERIPHERAL",
                    "message": "Pin %s was requested for ip %s but generated for %s"
                               % (pin, ip, ", ".join(sorted({h["peripheral"] for h in hits}))),
                })
                continue
            wanted = _signal_names(item.get("signal"))
            if wanted:
                signals = {h["signal"] for h in ok_hits}
                if not any(w in signals for w in wanted):
                    errors.append({
                        "code": "WRONG_SIGNAL",
                        "message": "Pin %s: requested signal %s, generated %s"
                                   % (pin, "/".join(wanted), ", ".join(sorted(signals))),
                    })
    for entry in generated:
        segments = pin_data.pin_segments(entry["pin_signal"]) or [entry["pin"]]
        if not any(segment in requested for segment in segments):
            warnings.append({
                "code": "UNREQUESTED_PIN",
                "message": "pin_mux.c configures %s which is not in pin_info" % entry["pin"],
            })
    return errors, warnings


def manifest_pins(manifest: Dict[str, Any]) -> List[str]:
    """Pin names mentioned in board_map.pin_map[*].to_pin (comma separated allowed)."""
    pins: List[str] = []
    board_map = manifest.get("board_map") if isinstance(manifest, dict) else None
    rows = board_map.get("pin_map") if isinstance(board_map, dict) else None
    for row in rows or []:
        if not isinstance(row, dict):
            continue
        text = row.get("to_pin")
        if not isinstance(text, str) or text.strip().lower().startswith("n/a"):
            continue
        for piece in text.split(","):
            token = piece.strip().split(" ")[0]
            if _PIN_TOKEN.fullmatch(token):
                pins.append(token)
    return pins


def _pin_key(pin: str) -> str:
    """P1_8 and PIO1_8 name the same pin on parts that use either spelling."""
    match = re.match(r"^(?:PIO|P)(\d+_\d+)$", pin)
    return match.group(1) if match else pin


def check_manifest(manifest: Dict[str, Any], pin_info: List[Dict[str, Any]]
                   ) -> Tuple[List[Dict[str, str]], List[Dict[str, str]]]:
    errors: List[Dict[str, str]] = []
    warnings: List[Dict[str, str]] = []
    requested = {}
    for item in pin_info:
        if isinstance(item, dict):
            for pin in item.get("pins") or []:
                if isinstance(pin, str):
                    requested[_pin_key(pin)] = pin
    planned = {}
    for pin in manifest_pins(manifest):
        planned[_pin_key(pin)] = pin
    for key, pin in sorted(planned.items()):
        if key not in requested:
            errors.append({
                "code": "MANIFEST_PIN_NOT_REQUESTED",
                "message": "Manifest pin_map names %s but pin_info does not request it" % pin,
            })
    for key, pin in sorted(requested.items()):
        if key not in planned:
            warnings.append({
                "code": "PIN_NOT_IN_MANIFEST",
                "message": "pin_info requests %s which is not in the manifest pin_map" % pin,
            })
    return errors, warnings


def _load_json(path: str) -> Any:
    with open(path, "r", encoding="utf-8") as handle:
        return json.load(handle)


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="Compare pin_info with generated pin_mux.c")
    parser.add_argument("--pin-info", required=True)
    parser.add_argument("--pin-mux", required=True)
    parser.add_argument("--manifest")
    args = parser.parse_args(argv)

    try:
        pin_info = _load_json(args.pin_info)
        if isinstance(pin_info, dict) and "pin_info" in pin_info:
            pin_info = pin_info["pin_info"]
        if not isinstance(pin_info, list):
            raise ValueError("pin_info must be a JSON array")
        text = Path(args.pin_mux).read_text(encoding="utf-8", errors="replace")
        manifest = _load_json(args.manifest) if args.manifest else None
    except (OSError, ValueError) as exc:
        print("ERROR[INPUT]: %s" % exc)
        print("RESULT=fail")
        return 2

    generated = parse_pin_mux(text)
    errors, warnings = check_pin_info(pin_info, generated)
    if manifest is not None:
        m_err, m_warn = check_manifest(manifest, pin_info)
        errors += m_err
        warnings += m_warn
    if not generated:
        errors.append({"code": "NO_PIN_LIST",
                       "message": "No pin_list YAML block found in %s" % args.pin_mux})

    print("PIN_MUX_PINS=%d" % len(generated))
    print("PIN_ERRORS=%d" % len(errors))
    print("PIN_WARNINGS=%d" % len(warnings))
    for item in errors:
        print("ERROR[%s]: %s" % (item["code"], item["message"]))
    for item in warnings:
        print("WARN[%s]: %s" % (item["code"], item["message"]))
    print("RESULT=%s" % ("fail" if errors else "pass"))
    return 1 if errors else 0


if __name__ == "__main__":
    sys.exit(main())
