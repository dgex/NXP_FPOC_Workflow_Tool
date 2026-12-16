#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# Phase 1 helper for the board-migrator skill.
#
# Deterministically parse a source project's STRUCTURED hardware-config artifact
# into a normalized JSON document that describes the MCU, the peripherals it uses,
# the per-pin signal/mode/label mapping, the clock tree, and per-peripheral
# parameters. This is the reliable, machine-readable replacement for having an
# LLM "read" a schematic PDF/image.
#
# Supported formats (auto-detected by extension/name):
#   - STM32CubeMX ".ioc"          (fully parsed: key=value)
#   - Zephyr devicetree ".dts/.dtsi/.overlay"  (stub: reports unsupported)
#   - ESP-IDF "sdkconfig"         (stub: reports unsupported)
#   - Arduino "pins_arduino.h"    (stub: reports unsupported)
#
# Output (stdout, JSON):
#   {
#     "source_file": "<path>",
#     "format": "ioc" | "devicetree" | "sdkconfig" | "arduino" | "unknown",
#     "mcu": "<part number or null>",
#     "board": "<board name or null>",
#     "peripherals": ["USART1", "SPI5", ...],
#     "pins": [{"pin": "PF9", "signal": "SPI5_MOSI", "mode": "...", "label": "..."}],
#     "clocks": {"HCLKFreq_Value": "168000000", ...},
#     "params": {"USART1.BaudRate": "115200", ...},
#     "notes": ["..."]
#   }
#
# The parser never guesses. If a format is not supported, it emits an "unknown"
# document with a note telling the caller to fall back to init code or (last
# resort) the schematic. ASCII-only output.

import json
import os
import sys


def _classify(path):
    name = os.path.basename(path).lower()
    _, ext = os.path.splitext(name)
    if ext == ".ioc":
        return "ioc"
    if ext in (".dts", ".dtsi", ".overlay"):
        return "devicetree"
    if name == "sdkconfig" or name.startswith("sdkconfig"):
        return "sdkconfig"
    if name == "pins_arduino.h":
        return "arduino"
    return "unknown"


def _read_kv(path):
    # STM32CubeMX .ioc is a flat key=value file (values may contain escaped
    # colons "\:"). Comments start with '#'. Return an ordered dict-like list.
    pairs = []
    with open(path, "r", encoding="utf-8", errors="replace") as fh:
        for raw in fh:
            line = raw.rstrip("\n").rstrip("\r")
            if not line or line.startswith("#"):
                continue
            if "=" not in line:
                continue
            key, val = line.split("=", 1)
            pairs.append((key.strip(), val.strip()))
    return pairs


def parse_ioc(path):
    pairs = _read_kv(path)
    kv = {}
    for k, v in pairs:
        kv[k] = v

    doc = {
        "source_file": path,
        "format": "ioc",
        "mcu": kv.get("Mcu.Name") or kv.get("Mcu.UserName"),
        "board": kv.get("board"),
        "peripherals": [],
        "pins": [],
        "clocks": {},
        "params": {},
        "notes": [],
    }

    # Peripherals: Mcu.IP0, Mcu.IP1, ... list the enabled IP blocks.
    ip_items = []
    for k, v in kv.items():
        if k.startswith("Mcu.IP") and k != "Mcu.IPNb":
            # k like "Mcu.IP10"; keep numeric order.
            suffix = k[len("Mcu.IP"):]
            if suffix.isdigit():
                ip_items.append((int(suffix), v))
    ip_items.sort(key=lambda t: t[0])
    doc["peripherals"] = [v for _, v in ip_items]

    # Pins: any key of the form "<PIN>.Signal" identifies a used pin. The pin
    # token is the part before the first '.'. Collect Signal / Mode / Label.
    # CubeMX pin tokens can include a bank suffix (e.g. "PC14/OSC32_IN"),
    # so split only on the FIRST '.'.
    pin_names = []
    seen = set()
    for k, v in pairs:
        if "." not in k:
            continue
        pin, attr = k.split(".", 1)
        # Heuristic: real pin tokens start with 'P' + a port letter, and are not
        # virtual (VP_*) or peripheral-config keys (RCC., SPI5., USART1., etc.).
        if not pin.startswith("P"):
            continue
        if pin.startswith("VP_") or pin.startswith("Pin") or pin == "PinOutPanel":
            continue
        if attr == "Signal":
            if pin not in seen:
                seen.add(pin)
                pin_names.append(pin)

    for pin in pin_names:
        entry = {
            "pin": pin,
            "signal": kv.get(pin + ".Signal"),
            "mode": kv.get(pin + ".Mode"),
            "label": kv.get(pin + ".GPIO_Label"),
        }
        doc["pins"].append(entry)

    # Clocks: RCC.*Freq_Value and key dividers.
    for k, v in kv.items():
        if k.startswith("RCC.") and (
            k.endswith("Freq_Value") or "Divider" in k or k.endswith("_VALUE")
        ):
            doc["clocks"][k] = v

    # Params: per-peripheral config lines for the enabled IPs (baud, mode, etc.).
    ip_prefixes = tuple(p + "." for p in doc["peripherals"])
    for k, v in kv.items():
        if k.startswith(ip_prefixes):
            # Skip the IPParameters index line; keep concrete settings.
            if k.endswith(".IPParameters"):
                continue
            doc["params"][k] = v

    doc["notes"].append(
        "Parsed %d pins and %d peripherals from CubeMX .ioc."
        % (len(doc["pins"]), len(doc["peripherals"]))
    )
    return doc


def parse_unsupported(path, fmt):
    hint = {
        "devicetree": "Parse the &node { ... } blocks for peripheral -> pins + attached parts.",
        "sdkconfig": "Parse CONFIG_* entries for enabled peripherals and pin assignments.",
        "arduino": "Parse the pin-number macros; cross-reference the variant pinmap.",
        "unknown": "Unrecognized format.",
    }.get(fmt, "Unrecognized format.")
    return {
        "source_file": path,
        "format": fmt,
        "mcu": None,
        "board": None,
        "peripherals": [],
        "pins": [],
        "clocks": {},
        "params": {},
        "notes": [
            "Structured parsing for '%s' is not implemented in this helper." % fmt,
            hint,
            "Fall back to the source init/pin-config code, then (last resort) the schematic "
            "(flag facts 'unverified').",
        ],
    }


def main(argv):
    if len(argv) < 2:
        sys.stderr.write(
            "usage: parse_source_config.py <config-file> [--out <file.json>]\n"
        )
        return 2
    path = argv[1]
    out_path = None
    if "--out" in argv:
        i = argv.index("--out")
        if i + 1 < len(argv):
            out_path = argv[i + 1]

    if not os.path.isfile(path):
        sys.stderr.write("error: file not found: %s\n" % path)
        return 2

    fmt = _classify(path)
    if fmt == "ioc":
        doc = parse_ioc(path)
    else:
        doc = parse_unsupported(path, fmt)

    text = json.dumps(doc, indent=2)
    if out_path:
        with open(out_path, "w", encoding="utf-8") as fh:
            fh.write(text + "\n")
        sys.stderr.write("wrote %s\n" % out_path)
    else:
        sys.stdout.write(text + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
