#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""gen_config.py - local CLI wrapper around config_core.generate_config.

The pin-clock-config skill runs this script as a plain local subprocess. It
validates pin_info against the device data, injects the pins into the SoC
`.mex` template, runs the locally installed NXP Config Tools headless, copies
the 4 generated files into --out-dir and then checks that every requested pin
really is in the generated pin_mux.c.

Usage:
    python gen_config.py --soc MCXN947VDFT --board FRDM-MCXN947 \
        --pin-info pin_info.json --out-dir path/to/board

Arguments:
    --soc            SoC part number (a full part such as MCXN947VDFT; a short
                     name such as MCXN947 is matched to the first device file).
    --board          Board name (e.g. FRDM-MCXN947). Used to resolve the default SoC.
    --pin-info       Path to a JSON file holding the pin_info array (a list of
                     {"ip", "pins", "signal"?, "options"?} objects).
    --out-dir        Directory to receive the 4 generated files. Created if missing.
    --tools-path     Config Tools install folder (the one that contains bin/).
                     Overrides MCUX_CONFIG_TOOLS_PATH. Without any path the newest
                     installed MCUX_CFG_<version> is used.
    --tools-version  Use exactly this installed version (for example 26.09).
    --no-new-configuration
                     Do not ask the tool to create the starting configuration;
                     use the bundled template (offline use / reproducing an old run).
    --manifest       migration_manifest.json. When given, the structured clock
                     targets (board_map.clock_map[*].target / .config) are compared
                     with the generated clock_config.c (see clock_check.py); a
                     mismatch fails the run with stage "clock_check".

Behavior:
    * Generation runs in a private temp directory so it never clobbers --out-dir
      on a partial or failed run.
    * On success the 4 files are copied into --out-dir and a JSON result with
      "ok": true is printed to stdout; exit code 0. The result names the Config
      Tools version, the core the files belong to, and any warnings.
    * On failure the structured result (errors, config_tools, pin_check) is
      printed to stdout as JSON; exit code 1.
"""

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path

# Make the bundled engine importable regardless of the caller's CWD.
SCRIPT_DIR = Path(__file__).resolve().parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

import config_core  # noqa: E402  (import after sys.path setup)

OUTPUT_FILES = ("pin_mux.c", "pin_mux.h", "clock_config.c", "clock_config.h")


def _die(result: dict) -> None:
    """Print a JSON result and exit non-zero."""
    print(json.dumps(result, indent=2))
    sys.exit(1)


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Generate NXP pin_mux + clock_config via local NXP Config Tools."
    )
    parser.add_argument("--soc", required=True, help="SoC part number, e.g. MCXN947VDFT")
    parser.add_argument("--board", required=True, help="Board name, e.g. FRDM-MCXN947")
    parser.add_argument("--pin-info", required=True,
                        help="Path to JSON file containing the pin_info array.")
    parser.add_argument("--out-dir", required=True,
                        help="Directory to receive the 4 generated files.")
    parser.add_argument("--tools-path", default=None,
                        help="Config Tools install folder (contains bin/).")
    parser.add_argument("--tools-version", default=None,
                        help="Use exactly this installed Config Tools version.")
    parser.add_argument("--no-new-configuration", action="store_true",
                        help="Use the bundled template instead of a configuration "
                             "created by the installed tool.")
    parser.add_argument("--manifest", default=None,
                        help="migration_manifest.json; compare its structured clock "
                             "targets with the generated clock_config.c.")
    args = parser.parse_args()

    # ---- Load pin_info -----------------------------------------------------
    pin_info_path = Path(args.pin_info).resolve()
    if not pin_info_path.exists():
        _die({
            "ok": False,
            "stage": "input",
            "errors": [{"code": "PIN_INFO_NOT_FOUND",
                        "message": f"pin-info file not found: {pin_info_path}"}],
            "message": "pin-info file not found.",
        })

    try:
        with open(str(pin_info_path), "r", encoding="utf-8") as f:
            pin_info = json.load(f)
    except Exception as e:  # noqa: BLE001 - surface any parse error to caller
        _die({
            "ok": False,
            "stage": "input",
            "errors": [{"code": "PIN_INFO_PARSE_ERROR", "message": str(e)}],
            "message": "pin-info file is not valid JSON.",
        })

    # Accept either a bare list or {"pin_info": [...]} for convenience.
    if isinstance(pin_info, dict) and "pin_info" in pin_info:
        pin_info = pin_info["pin_info"]

    if not isinstance(pin_info, list):
        _die({
            "ok": False,
            "stage": "input",
            "errors": [{"code": "PIN_INFO_BAD_SHAPE",
                        "message": "pin_info must be a JSON array of objects."}],
            "message": "pin_info must be a JSON array.",
        })

    # ---- Optional manifest (clock targets) ---------------------------------
    manifest = None
    if args.manifest:
        try:
            with open(str(Path(args.manifest).resolve()), "r", encoding="utf-8") as f:
                manifest = json.load(f)
        except Exception as e:  # noqa: BLE001 - surface any read/parse error to caller
            _die({
                "ok": False,
                "stage": "input",
                "errors": [{"code": "MANIFEST_UNREADABLE",
                            "message": f"cannot read manifest {args.manifest}: {e}"}],
                "message": "The manifest file could not be read.",
            })

    # ---- Generate in a private temp dir ------------------------------------
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    tmp_root = Path(tempfile.mkdtemp(prefix="pinclk_"))
    try:
        result = config_core.generate_config(
            soc_part_number=args.soc,
            board_name=args.board,
            pin_info=pin_info,
            output_dir=str(tmp_root),
            tools_path=args.tools_path,
            tools_version=args.tools_version,
            new_configuration=not args.no_new_configuration,
            manifest=manifest,
        )

        if not result.get("ok"):
            # Pass the structured failure straight through to the caller.
            _die(result)

        # ---- Copy the 4 files into --out-dir -------------------------------
        board_dir = Path(result["board_dir"])
        copied = []
        missing = []
        for name in OUTPUT_FILES:
            src = board_dir / name
            if src.exists():
                dst = out_dir / name
                shutil.copy2(str(src), str(dst))
                copied.append(str(dst))
            else:
                missing.append(name)

        if missing:
            _die({
                "ok": False,
                "stage": "copy",
                "board_dir": str(board_dir),
                "config_files": copied,
                "missing_files": missing,
                "errors": [{"code": "MISSING_AFTER_COPY",
                            "message": "Missing: " + ", ".join(missing)}],
                "message": "Generation succeeded but some files were missing.",
            })

        print(json.dumps({
            "ok": True,
            "stage": "done",
            "out_dir": str(out_dir),
            "core": result.get("core", ""),
            "other_cores": sorted(result.get("other_cores", {}).keys()),
            "config_files": copied,
            "missing_files": [],
            "pin_validation": result.get("pin_validation"),
            "pin_check": result.get("pin_check"),
            "clock_check": result.get("clock_check"),
            "config_tools": result.get("config_tools"),
            "configuration": result.get("configuration"),
            "pin_data": result.get("pin_data"),
            "warnings": result.get("warnings", []),
            "message": f"All {len(copied)} files written to {out_dir}.",
        }, indent=2))
        sys.exit(0)

    finally:
        shutil.rmtree(str(tmp_root), ignore_errors=True)


if __name__ == "__main__":
    main()
