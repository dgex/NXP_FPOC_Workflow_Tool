#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""Extract the build environment from a project's mcux_include.json.

Used by `fpoc.py build` (read_env). It is also a small command line helper that
prints the same values as CMD `set "KEY=VALUE"` lines. Before Step 10 two copies
of this reader existed (an inline one in build_project.sh and this file for
build_project.bat); there is now only this one.

Reads configurePresets[].environment and returns the three keys the build needs.

Usage:
    python build_env_from_mcux.py <mcux_include.json> <config>

Prints (only for keys that are present):
    set "ARMGCC_DIR=..."
    set "SdkRootDirPath=..."
    set "MCUX_VENV_PATH=..."
"""
import json
import sys

KEYS = ("ARMGCC_DIR", "SdkRootDirPath", "MCUX_VENV_PATH")


def read_env(path, config):
    """Return {key: value} for the build keys found in mcux_include.json.

    Prefers the environment of the preset that matches this config (or its -env
    helper preset); otherwise folds in the environment of every preset. Any
    problem (missing file, bad JSON, wrong shape) gives an empty dict. Empty
    values are left out.
    """
    try:
        with open(path, "r", encoding="utf-8-sig") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(data, dict):
        return {}
    presets = data.get("configurePresets", [])
    if not isinstance(presets, list):
        return {}
    presets = [p for p in presets if isinstance(p, dict)]

    env = {}
    for preset in presets:
        if preset.get("name") in (config, config + "-env"):
            env.update(preset.get("environment") or {})
    if not env:
        for preset in presets:
            env.update(preset.get("environment") or {})

    found = {}
    for key in KEYS:
        val = env.get(key)
        if val:
            found[key] = str(val)
    return found


def main() -> int:
    if len(sys.argv) < 3:
        return 0
    found = read_env(sys.argv[1], sys.argv[2])
    for key in KEYS:
        if key in found:
            print('set "%s=%s"' % (key, found[key]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
