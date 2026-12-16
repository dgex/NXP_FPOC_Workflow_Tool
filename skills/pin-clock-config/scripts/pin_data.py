#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""Pin data helpers shared by the validator and the generator.

The bundled device files (scripts/data/devices/<part>.json) are the legality
source: a list of {pin_num, pin_signal, peripherals}. `pin_signal` is the pin
name followed by its alternate functions, joined with '/'. The pin name is the
first segment and uses the family's own naming (P1_8, PIO1_8, PTA5, GPIO_AD_B0_00),
so a pin is legal when it is present in this data - not when it matches a
per-family regular expression.

Nothing here guesses: a pin that is not in the data, or an IP that the pin
cannot mux to, comes back as a problem with a precise code.
"""

import json
import re
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_ALIAS_RE = re.compile(r"^(P|PIO)(\d+_\d+)$")


def is_rt_soc(soc: str) -> bool:
    return bool(re.match(r"^MIMXRT\d+", soc or "", re.IGNORECASE))


def resolve_device_file(devices_dir: Path, soc: str) -> Tuple[Optional[Path], str]:
    """Find the device JSON for a part number.

    Order: exact file name, then the first file whose name starts with the
    given text (MCXN947 -> MCXN947VAB.json), then a file whose name is a prefix
    of the given text. Returns (path or None, how it was found).
    """
    if not soc:
        return None, "none"
    exact = devices_dir / (soc + ".json")
    if exact.exists():
        return exact, "exact"
    try:
        names = sorted(p.name for p in devices_dir.iterdir()
                       if p.suffix.lower() == ".json")
    except OSError:
        return None, "none"
    upper = soc.upper()
    for name in names:
        if name[:-5].upper().startswith(upper):
            return devices_dir / name, "prefix"
    for name in names:
        stem = name[:-5].upper()
        if stem and upper.startswith(stem):
            return devices_dir / name, "prefix"
    return None, "none"


def load_device(devices_dir: Path, soc: str) -> Tuple[Optional[List[Dict[str, Any]]],
                                                      Optional[Path], str]:
    """Load the device data. Returns (data or None, path or None, note)."""
    path, how = resolve_device_file(devices_dir, soc)
    if path is None:
        return None, None, "no device file for %s in %s" % (soc, devices_dir)
    try:
        with open(str(path), "r", encoding="utf-8") as handle:
            data = json.load(handle)
    except (OSError, ValueError) as exc:
        return None, path, "device file %s could not be read: %s" % (path.name, exc)
    if not isinstance(data, list):
        return None, path, "device file %s is not a list" % path.name
    return data, path, how


def pin_segments(pin_signal: str) -> List[str]:
    return [s.strip() for s in (pin_signal or "").split("/") if s.strip()]


def pin_name(pin_signal: str) -> str:
    segments = pin_segments(pin_signal)
    return segments[0] if segments else ""


def find_pin_entries(data: List[Dict[str, Any]], pin: str) -> List[Dict[str, Any]]:
    """Entries whose pin_signal has `pin` as an exact segment (first segment first)."""
    first: List[Dict[str, Any]] = []
    other: List[Dict[str, Any]] = []
    for entry in data:
        segments = pin_segments(entry.get("pin_signal", ""))
        if not segments:
            continue
        if segments[0] == pin:
            first.append(entry)
        elif pin in segments[1:]:
            other.append(entry)
    return first + other


def alias_suggestion(data: List[Dict[str, Any]], pin: str) -> Optional[str]:
    """Return the Px_y <-> PIOx_y spelling that exists in the data, if any."""
    match = _ALIAS_RE.match(pin or "")
    if not match:
        return None
    other = ("PIO" if match.group(1) == "P" else "P") + match.group(2)
    return other if find_pin_entries(data, other) else None


def filter_peripherals(ip: str, pin_signal: str, peripherals: Dict[str, Any]) -> Dict[str, Any]:
    """Pick the peripheral of one pin entry that the requested IP refers to.

    An exact peripheral name wins (LP_FLEXCOMM4). Otherwise the legacy rules
    apply: the IP families whose pin names carry a function hint (I2C -> SDA),
    then the first peripheral whose name contains the IP.
    """
    ip_upper = ip.upper()
    for name, value in peripherals.items():
        if name.upper() == ip_upper:
            return {name: value}

    pin_signal_upper = pin_signal.upper()
    ip_patterns = {
        "I2S": ["I2S_BRIDGE_CLK", "I2S_BRIDGE_WS", "MCLK"],
        "I2C": ["SDA", "SCL"],
        "SPI": ["SCK", "MISO", "MOSI", "SSEL"],
        "UART": ["RXD", "TXD", "RTS", "CTS"],
    }
    if ip_upper in ip_patterns:
        for pattern in ip_patterns[ip_upper]:
            if pattern in pin_signal_upper:
                for name, value in peripherals.items():
                    if ip_upper in name.upper() or "FLEXCOMM" in name.upper():
                        return {name: value}

    for name, value in peripherals.items():
        if ip_upper in name.upper():
            return {name: value}
    return {}


def candidate_peripherals(ip: str, peripherals: Dict[str, Any]) -> List[str]:
    ip_upper = ip.upper()
    return sorted(name for name in peripherals if ip_upper in name.upper())


def match_requested(
    data: List[Dict[str, Any]], pin_info: List[Dict[str, Any]]
) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
    """Match every requested (ip, pin) against the device data.

    Returns (matched, problems). A request is never dropped silently: it is
    either in `matched` or described in `problems`.

    matched item: {ip, pin, pin_num, pin_signal, peripheral, signal, note?}
    problem item: {code, ip, pin, message, suggestion?}
    Problem codes: PIN_NOT_FOUND, IP_NOT_ON_PIN.
    """
    matched: List[Dict[str, Any]] = []
    problems: List[Dict[str, Any]] = []
    seen = set()

    for item in pin_info:
        if not isinstance(item, dict):
            continue
        ip = item.get("ip")
        ip = ip.strip() if isinstance(ip, str) else ""
        pins = item.get("pins") or []
        if not ip or not isinstance(pins, list):
            continue
        for pin in pins:
            if not isinstance(pin, str):
                continue
            key = (pin, ip.upper())
            if key in seen:
                continue
            seen.add(key)

            entries = find_pin_entries(data, pin)
            if not entries:
                suggestion = alias_suggestion(data, pin)
                problems.append({
                    "code": "PIN_NOT_FOUND",
                    "ip": ip,
                    "pin": pin,
                    "message": "Pin %s is not in the device data" % pin,
                    "suggestion": ("Use the device's own spelling: %s" % suggestion)
                    if suggestion else
                    "Use a pin name from the device data (first segment of pin_signal)",
                })
                continue

            chosen = None
            for entry in entries:
                picked = filter_peripherals(ip, entry.get("pin_signal", ""),
                                            entry.get("peripherals", {}))
                if picked:
                    peripheral, signal = next(iter(picked.items()))
                    others = candidate_peripherals(ip, entry.get("peripherals", {}))
                    chosen = {
                        "ip": ip,
                        "pin": pin,
                        "pin_num": entry.get("pin_num"),
                        "pin_signal": entry.get("pin_signal", ""),
                        "peripheral": peripheral,
                        "signal": signal,
                    }
                    if len(others) > 1 and ip.upper() not in [o.upper() for o in others]:
                        chosen["note"] = (
                            "ip '%s' matches several peripherals on %s (%s); "
                            "chose %s - name the exact instance in 'ip' to be sure"
                            % (ip, pin, ", ".join(others[:8]), peripheral))
                    break
            if chosen:
                matched.append(chosen)
                continue

            available = sorted({name for e in entries
                                for name in e.get("peripherals", {})})
            problems.append({
                "code": "IP_NOT_ON_PIN",
                "ip": ip,
                "pin": pin,
                "message": "Pin %s cannot mux to IP '%s'" % (pin, ip),
                "suggestion": "Peripherals on this pin: %s" % (
                    ", ".join(available[:60]) + (" ..." if len(available) > 60 else "")),
            })
    return matched, problems
