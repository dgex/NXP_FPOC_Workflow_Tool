#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""Read the device data that the installed NXP Config Tools keep on disk.

The tools store one data folder per tool release (Windows):

    C:\\ProgramData\\NXP\\mcu_data_<tool version>\\
        processors\\<MCU>\\ksdk2_0\\<MCU>.xml
        processors\\<MCU>\\ksdk2_0\\<PART>\\signal_configuration.xml   (pin model)
        boards\\<BOARD>\\ksdk2_0\\<BOARD>.mex

The folder for an MCU appears the first time the tool is asked for it (the
tool downloads it on demand, also in headless mode). The pin model
(signal_configuration.xml) is the data the tool itself routes pins with, so it
is the authority for "which pin can mux to which peripheral" for THIS tool
version. The bundled scripts/data/devices/*.json are only the offline fallback.

Env MCUX_CONFIG_MCU_DATA_DIR names a data folder explicitly (the folder that
contains processors/). Only the Windows default location has been verified; on
other systems set the env variable.
"""

import os
import re
import sys
import xml.etree.ElementTree as ET
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

# The data id the tool expects for -SDKversion (NOT a release number).
MCU_DATA_ID = "ksdk2_0"


def data_root(tool_version: Optional[str] = None,
              explicit: Optional[str] = None) -> Optional[Path]:
    """Folder that holds processors/ for the given tool version, or None."""
    text = explicit or os.environ.get("MCUX_CONFIG_MCU_DATA_DIR")
    if text:
        path = Path(text)
        return path if path.is_dir() else None
    if not tool_version or tool_version == "unknown":
        return None
    if sys.platform.startswith("win"):
        base = Path(os.environ.get("ProgramData") or r"C:\ProgramData") / "NXP"
        path = base / ("mcu_data_" + tool_version)
        return path if path.is_dir() else None
    return None


def list_parts(root: Optional[Path], mcu: str) -> List[str]:
    """Part ids that have their own data folder for this MCU."""
    if root is None or not mcu:
        return []
    folder = root / "processors" / mcu / MCU_DATA_ID
    try:
        return sorted(p.name for p in folder.iterdir()
                      if p.is_dir() and p.name.upper().startswith(mcu.upper()))
    except OSError:
        return []


def resolve_part(root: Optional[Path], mcu: str, soc: str) -> Optional[str]:
    """The installed part whose id is the longest prefix of `soc`.

    MCXN947VDFT -> MCXN947VDF (the tool's part ids have no temperature or
    packing suffix). Returns None when nothing matches, so the tool may pick
    its default package.
    """
    upper = (soc or "").upper()
    best = None
    for part in list_parts(root, mcu):
        if upper.startswith(part.upper()) and (best is None or len(part) > len(best)):
            best = part
    return best


_MCU_RE = re.compile(r"^(MCX[A-Z]\d+|MIMXRT\d+|LPC\d+)", re.IGNORECASE)


def mcu_name(soc: str, root: Optional[Path] = None) -> Optional[str]:
    """The tool's MCU name for a part number (MCXN947VDFT -> MCXN947).

    When the data folder is known and already holds a processor folder for it,
    that folder's own spelling is returned. None when the name cannot be derived.
    """
    match = _MCU_RE.match(soc or "")
    if not match:
        return None
    base = match.group(1).upper()
    if root is not None:
        try:
            names = sorted(p.name for p in (root / "processors").iterdir() if p.is_dir())
        except OSError:
            names = []
        exact = [n for n in names if n.upper() == base]
        if exact:
            return exact[0]
        longer = sorted((n for n in names if n.upper().startswith(base)), key=len)
        if longer:
            return longer[0]
    return base


def board_installed(root: Optional[Path], board: str) -> bool:
    if root is None or not board:
        return False
    return (root / "boards" / board / MCU_DATA_ID).is_dir()


def installed_boards(root: Optional[Path], mcu: str) -> List[str]:
    """Boards in the data folder whose .mex belongs to this MCU (sorted).

    Used to find an EVK for an MCU when the requested board is unknown to the
    tool: a board-based configuration keeps the board's clock configurations.
    """
    if root is None or not mcu:
        return []
    found = []
    try:
        names = sorted(p.name for p in (root / "boards").iterdir() if p.is_dir())
    except OSError:
        return []
    for name in names:
        mex = root / "boards" / name / MCU_DATA_ID / (name + ".mex")
        try:
            with open(str(mex), "r", encoding="utf-8", errors="replace") as handle:
                head = handle.read(6000)
        except OSError:
            continue
        processor = mex_info(head).get("processor", "")
        if processor and (processor.upper().startswith(mcu.upper())
                          or mcu.upper().startswith(processor.upper())):
            found.append(name)
    return found


def _signal_text(ref: "ET.Element") -> str:
    signal = ref.get("signal") or ""
    channel = ref.get("channel")
    return signal if channel is None else "%s, %s" % (signal, channel)


def _pick(peripheral: str, values: List[str], pin_name: str) -> str:
    """One signal per peripheral on a pin.

    A peripheral may appear several times on one pin (SCT0 input 0..7). The
    value whose <PERIPHERAL>_<SIGNAL><CHANNEL> shows up in the pin name wins
    (SCT0_IN2 on PIO1_10 -> 'IN, 2'); otherwise the last one is kept.
    """
    if len(values) > 1:
        upper = pin_name.upper()
        for value in values:
            key = (peripheral + "_" + re.sub(r"[ ,]", "", value)).upper()
            if key in upper:
                return value
    return values[-1]


def load_pins(root: Optional[Path], mcu: str, part: str
              ) -> Tuple[Optional[List[Dict[str, Any]]], Optional[Path], str]:
    """Pin table of a part in the shape of the bundled device files.

    Returns (data or None, path or None, note). Item: {pin_num, pin_signal,
    peripherals: {peripheral: 'SIGNAL[, channel]'}}.
    """
    if root is None or not mcu or not part:
        return None, None, "no installed data for %s %s" % (mcu, part)
    path = root / "processors" / mcu / MCU_DATA_ID / part / "signal_configuration.xml"
    if not path.is_file():
        return None, None, "no pin model at %s" % path
    data: List[Dict[str, Any]] = []
    try:
        for _event, element in ET.iterparse(str(path), events=("end",)):
            if element.tag != "pin":
                continue
            name = element.get("name") or ""
            values: Dict[str, List[str]] = {}
            for ref in element.iter("peripheral_signal_ref"):
                values.setdefault(ref.get("peripheral") or "", []).append(_signal_text(ref))
            data.append({
                "pin_num": element.get("coords"),
                "pin_signal": name,
                "peripherals": {per: _pick(per, vals, name)
                                for per, vals in values.items() if per},
            })
            element.clear()
    except (ET.ParseError, OSError) as exc:
        return None, path, "pin model %s could not be read: %s" % (path, exc)
    if not data:
        return None, path, "pin model %s has no pins" % path
    return data, path, "installed"


def mex_info(text: str) -> Dict[str, str]:
    """processor / package / board / selected core / data version of a .mex."""
    def first(pattern: str) -> str:
        match = re.search(pattern, text)
        return match.group(1).strip() if match else ""
    return {
        "processor": first(r"<processor>([^<]*)</processor>"),
        "package": first(r"<package>([^<]*)</package>"),
        "board": first(r"<board>([^<]*)</board>"),
        "core": first(r'<cores selected="([^"]*)"'),
        "data_version": first(r"<processor_version>([^<]*)</processor_version>"),
    }


def check_new_mex(info: Dict[str, str], mcu: str, board: Optional[str]) -> List[str]:
    """Why a freshly created .mex cannot be trusted (empty list = fine).

    The tool exits 0 with an empty configuration for an unknown MCU or board,
    and it quietly takes the board's own MCU when -Board and -MCU disagree.
    """
    problems = []
    processor = info.get("processor", "")
    if not processor or not info.get("package"):
        problems.append("the tool created an empty configuration (unknown MCU or board)")
        return problems
    if not (processor.upper().startswith(mcu.upper())
            or mcu.upper().startswith(processor.upper())):
        problems.append("the configuration is for %s, not for %s" % (processor, mcu))
    if board and info.get("board", "").upper() != board.upper():
        problems.append("the configuration has board '%s', not '%s'"
                        % (info.get("board", ""), board))
    return problems
