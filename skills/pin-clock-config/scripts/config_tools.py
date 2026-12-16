#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""Locate the locally installed NXP Config Tools.

Lookup order (the first rule that applies decides; there is NO silent fallback
from a rule that was asked for explicitly to a different install):

  1. explicit path   (gen_config.py --tools-path, or the migration config value
                      tools.config_tools_path)
  2. env MCUX_CONFIG_TOOLS_PATH
  3. a scan of the standard install folders for MCUX_CFG_<version> folders:
       - if a version is requested (argument or env MCUX_CONFIG_TOOLS_VERSION)
         exactly that version is used, otherwise an error lists what exists
       - otherwise the NEWEST installed version is used

A path may be the install root (the folder that contains bin/) or the bin
folder itself. The result always names the version and where the decision came
from, so a run report can state exactly which tool produced the files.

Env MCUX_CONFIG_TOOLS_SEARCH_DIRS (os.pathsep separated) replaces the default
search folders; it exists mainly so tests do not depend on this machine.
"""

import os
import re
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

_FOLDER_RE = re.compile(r"^MCUX_CFG_(\d+(?:\.\d+)*)$", re.IGNORECASE)


def exe_name() -> str:
    return "tools.exe" if sys.platform.startswith("win") else "tools"


def default_search_dirs() -> List[Path]:
    """Folders that may contain MCUX_CFG_<version> installs."""
    override = os.environ.get("MCUX_CONFIG_TOOLS_SEARCH_DIRS")
    if override:
        return [Path(p) for p in override.split(os.pathsep) if p]
    if sys.platform.startswith("win"):
        return [
            Path(r"C:\NXP"),
            Path(r"C:\Program Files\NXP"),
            Path(r"C:\Program Files (x86)\NXP"),
        ]
    if sys.platform.startswith("linux"):
        return [Path("/opt/nxp"), Path.home() / "nxp", Path("/usr/local/nxp")]
    return []


def version_key(version: str) -> Tuple[int, ...]:
    """'26.09' -> (26, 9); '25.9' and '25.09' compare equal."""
    parts = []
    for piece in str(version).split("."):
        try:
            parts.append(int(piece))
        except ValueError:
            parts.append(0)
    return tuple(parts)


def _version_from_path(root: Path) -> str:
    for candidate in (root, root.parent):
        match = _FOLDER_RE.match(candidate.name)
        if match:
            return match.group(1)
    return "unknown"


def _resolve_explicit(path_text: str) -> Optional[Tuple[Path, Path]]:
    """Return (install_root, executable) for a root or bin folder, else None."""
    base = Path(path_text)
    exe = exe_name()
    if (base / "bin" / exe).exists():
        return base, base / "bin" / exe
    if (base / exe).exists():
        return base.parent, base / exe
    return None


def scan_installs(dirs: Optional[List[Path]] = None) -> List[Dict[str, str]]:
    """All installs found in the search folders, newest first."""
    found: List[Dict[str, str]] = []
    seen = set()
    for folder in (dirs if dirs is not None else default_search_dirs()):
        try:
            children = sorted(folder.iterdir())
        except OSError:
            continue
        for child in children:
            match = _FOLDER_RE.match(child.name)
            exe = child / "bin" / exe_name()
            if not match or not exe.exists():
                continue
            key = os.path.normcase(os.path.abspath(str(exe)))
            if key in seen:
                continue
            seen.add(key)
            found.append({
                "version": match.group(1),
                "root": str(child),
                "executable": str(exe),
            })
    found.sort(key=lambda item: version_key(item["version"]), reverse=True)
    return found


def find_config_tools(
    explicit_path: Optional[str] = None,
    version: Optional[str] = None,
    search_dirs: Optional[List[Path]] = None,
) -> Dict[str, Any]:
    """Locate the Config Tools. Never raises; check result['ok'].

    Success: {ok, executable, root, version, source, installed_versions}
    Failure: {ok: False, error, installed_versions}
    """
    installs = scan_installs(search_dirs)
    versions = [item["version"] for item in installs]

    env_path = os.environ.get("MCUX_CONFIG_TOOLS_PATH")
    for label, text in (("explicit path", explicit_path),
                        ("MCUX_CONFIG_TOOLS_PATH", env_path)):
        if not text:
            continue
        found = _resolve_explicit(text)
        if not found:
            return {
                "ok": False,
                "error": (
                    "Config Tools not found: %s '%s' has no bin/%s. Fix or "
                    "unset it (no other install is used when a path is given)."
                    % (label, text, exe_name())
                ),
                "installed_versions": versions,
            }
        root, exe = found
        return {
            "ok": True,
            "executable": str(exe),
            "root": str(root),
            "version": _version_from_path(root),
            "source": "explicit" if label == "explicit path" else "env_path",
            "installed_versions": versions,
        }

    wanted = version or os.environ.get("MCUX_CONFIG_TOOLS_VERSION")
    if wanted:
        for item in installs:
            if version_key(item["version"]) == version_key(wanted):
                return {
                    "ok": True,
                    "executable": item["executable"],
                    "root": item["root"],
                    "version": item["version"],
                    "source": "requested_version",
                    "installed_versions": versions,
                }
        return {
            "ok": False,
            "error": (
                "Config Tools not found: version %s was requested but the "
                "installed versions are: %s. Set MCUX_CONFIG_TOOLS_VERSION to "
                "one of them, unset it to use the newest, or pass --tools-path."
                % (wanted, ", ".join(versions) or "none")
            ),
            "installed_versions": versions,
        }

    if installs:
        best = installs[0]
        return {
            "ok": True,
            "executable": best["executable"],
            "root": best["root"],
            "version": best["version"],
            "source": "newest",
            "installed_versions": versions,
        }

    searched = ", ".join(str(p) for p in (search_dirs or default_search_dirs()))
    return {
        "ok": False,
        "error": (
            "Config Tools not found: no MCUX_CFG_<version> folder with bin/%s "
            "in: %s. Install NXP Config Tools or pass --tools-path / set "
            "MCUX_CONFIG_TOOLS_PATH." % (exe_name(), searched or "(no folders)")
        ),
        "installed_versions": [],
    }
