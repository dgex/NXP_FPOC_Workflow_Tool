#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""svd_find.py - find the CMSIS-SVD file of the target for the jlink MCP.

With an SVD file the jlink MCP tools (`read_peripheral`, `decode_register`)
return named fields instead of raw hex. This script finds the file so that
the agent can pass it to `set_svd_path`; nobody has to know where it lives.

Where it looks, in this order (first hit wins):
  1. The project itself: <project>/svd/*.xml|*.svd or <project>/*.svd. When
     --project is not given and --runners is, the folder above the runners.yaml
     folder is tried (output/<demo>/debug/runners.yaml -> output/<demo>).
  2. The SDK: <sdk>/svd/<PART>/<PART>_<core>.xml (also <sdk>/mcuxsdk/svd).
     The SDK root comes from --sdk, else from the run.init event of the
     board-migrator journal in --out, else from config.board_dir of the
     runners.yaml (the part before "/mcuxsdk/").

The part comes from, in this order: --device, the jlink --device= of the
runners.yaml (then the linkserver one, without ":BOARD"), the manifest
soc_part_number (free text such as "MCXN947 (package MCXN947VDF)": every word
is tried). A word matches a folder of <sdk>/svd when it is equal to the
folder name or starts with it; the longest folder name wins.

The core comes from --core, else the runners.yaml `--core=`, else the device
suffix (MCXN947_M33_0 -> cm33_core0). If a part has several SVD files and the
core does not pick exactly one, the script lists them and does NOT guess.

Usage:
  svd_find.py [--runners FILE] [--device NAME] [--core NAME] [--manifest FILE]
              [--project DIR] [--sdk DIR] [--out DIR]

Output (KEY=VALUE): SVD_PATH= (path or none), SVD_STATUS=found|ambiguous|
not_found, SVD_SOURCE=project|sdk, SVD_PART=, SVD_CORE=, SVD_TRIED=,
CANDIDATE[n]=, SVD_NOTE=, NEXT=.
Exit codes: 0 always when the arguments are usable (a missing SVD is advisory:
carry on with read_memory), 2 usage.
Standard library only. Python 3.8+.
"""

import argparse
import json
import os
import re
import sys

SVD_EXTENSIONS = (".xml", ".svd")


# ------------------------------------------------------------- readers
def read_runners(path):
    """(args_by_runner, board_dir) from a runners.yaml, without a YAML library."""
    args = {}
    board_dir = None
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            lines = fh.read().splitlines()
    except (IOError, OSError):
        return args, board_dir
    in_args = False
    runner = None
    for line in lines:
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if re.match(r"^args:\s*$", line):
            in_args, runner = True, None
            continue
        if in_args and re.match(r"^\S", line):
            in_args, runner = False, None
        match = re.match(r"^\s+board_dir:\s*(.+?)\s*$", line)
        if match:
            board_dir = match.group(1).strip("'\"")
            continue
        if not in_args:
            continue
        match = re.match(r"^\s{1,4}([A-Za-z0-9_-]+):\s*$", line)
        if match:
            runner = match.group(1)
            args.setdefault(runner, [])
            continue
        match = re.match(r"^\s+-\s+(.*?)\s*$", line)
        if match and runner is not None:
            args[runner].append(match.group(1).strip("'\""))
    return args, board_dir


def option_value(items, name):
    for item in items or []:
        if item.startswith(name + "="):
            return item[len(name) + 1:]
    return None


def device_from_runners(args):
    """jlink --device= first (verbatim), else linkserver --device= without ':BOARD'."""
    value = option_value(args.get("jlink"), "--device")
    if value:
        return value
    value = option_value(args.get("linkserver"), "--device")
    return value.split(":")[0] if value else None


def core_from_runners(args):
    for runner in ("linkserver", "jlink"):
        value = option_value(args.get(runner), "--core")
        if value:
            return value
    return None


def find_key(data, key):
    """First value stored under `key` anywhere in a JSON structure."""
    if isinstance(data, dict):
        if key in data and isinstance(data[key], str):
            return data[key]
        for item in data.values():
            found = find_key(item, key)
            if found:
                return found
    elif isinstance(data, list):
        for item in data:
            found = find_key(item, key)
            if found:
                return found
    return None


def read_manifest(path):
    try:
        with open(path, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (IOError, OSError, ValueError):
        return None, None
    return find_key(data, "soc_part_number"), find_key(data, "core_id")


def sdk_from_journal(out):
    """paths.evk_sdk of the run.init event of the board-migrator journal, or None."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.normpath(os.path.join(here, "..", "..", "board-migrator", "scripts"))
    if not os.path.isfile(os.path.join(scripts, "journal.py")):
        return None
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import journal
        jr = journal.Journal(out)
        if not jr.exists():
            return None
        events, _problems, _torn = jr.read()
        return (journal.run_paths(events) or {}).get("evk_sdk")
    except Exception:
        return None


def sdk_from_board_dir(board_dir):
    if not board_dir:
        return None
    norm = board_dir.replace("\\", "/")
    index = norm.lower().find("/mcuxsdk/")
    if index < 0:
        return None
    return norm[:index + len("/mcuxsdk")]


# --------------------------------------------------------------- names
def canon_core(text):
    """cm33_core0, m33_0, M33_0, cm33_core0 -> cm33_core0; cm4, m4 -> cm4; else lower."""
    low = str(text or "").strip().lower()
    match = re.match(r"^c?m(\d+)(?:_?(?:core)?_?(\d+))?$", low)
    if match:
        if match.group(2) is not None:
            return "cm%s_core%s" % (match.group(1), match.group(2))
        return "cm%s" % match.group(1)
    return low


def core_from_device(device):
    """'MCXN947_M33_0' -> 'cm33_core0'; no suffix -> None."""
    parts = str(device or "").split("_", 1)
    if len(parts) == 2 and re.match(r"^[Cc]?[Mm]\d+", parts[1]):
        return canon_core(parts[1])
    return None


def part_tokens(text):
    """Words of a part description that could be a part number, upper case, no repeats."""
    seen = []
    for word in re.findall(r"[A-Za-z][A-Za-z0-9]{3,}", str(text or "")):
        up = word.upper()
        if up not in seen:
            seen.append(up)
    return seen


def device_token(device):
    return str(device or "").split("_")[0].split(":")[0].upper()


def match_folder(token, folders):
    """The longest folder name that equals the token or is a prefix of it."""
    best = None
    for name in folders:
        up = name.upper()
        if token == up or token.startswith(up):
            if best is None or len(name) > len(best):
                best = name
    return best


# --------------------------------------------------------------- files
def looks_like_svd(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as fh:
            head = fh.read(4096)
    except (IOError, OSError):
        return False
    return "<device" in head


def list_svd(folder):
    try:
        names = sorted(os.listdir(folder))
    except OSError:
        return []
    found = []
    for name in names:
        full = os.path.join(folder, name)
        if name.lower().endswith(SVD_EXTENSIONS) and os.path.isfile(full) and looks_like_svd(full):
            found.append(full)
    return found


def pick_by_core(files, core, part=None):
    """Files whose name ends in the core (after an optional '<PART>_' prefix)."""
    if not core:
        return []
    want = canon_core(core)
    hits = []
    for path in files:
        stem = os.path.splitext(os.path.basename(path))[0]
        rest = stem
        if part and stem.upper().startswith(part.upper() + "_"):
            rest = stem[len(part) + 1:]
        elif "_" in stem:
            rest = stem.split("_", 1)[1]
        if canon_core(rest) == want or canon_core(stem) == want:
            hits.append(path)
    return hits


def svd_folders(sdk):
    for rel in ("svd", os.path.join("mcuxsdk", "svd")):
        folder = os.path.join(sdk, rel)
        if os.path.isdir(folder):
            return folder
    return None


# ---------------------------------------------------------------- main
def resolve(args):
    """Run the lookup. Returns a dict with status, path, source, part, core, candidates, note."""
    result = {"status": "not_found", "path": None, "source": None, "part": None,
              "core": None, "candidates": [], "note": "", "tried": []}
    runner_args, board_dir = ({}, None)
    if args.runners:
        runner_args, board_dir = read_runners(args.runners)
    manifest_part, manifest_core = (None, None)
    if args.manifest:
        manifest_part, manifest_core = read_manifest(args.manifest)

    device = args.device or device_from_runners(runner_args)
    core = (args.core or core_from_runners(runner_args) or core_from_device(device)
            or manifest_core)
    result["core"] = canon_core(core) if core else None

    # 1. the project's own svd
    project = args.project
    if not project and args.runners:
        project = os.path.dirname(os.path.dirname(os.path.abspath(args.runners)))
    if project and os.path.isdir(project):
        files = list_svd(os.path.join(project, "svd"))
        files += [p for p in list_svd(project) if p.lower().endswith(".svd")]
        if len(files) == 1:
            result.update(status="found", path=files[0], source="project")
            return result
        if len(files) > 1:
            hits = pick_by_core(files, core)
            if len(hits) == 1:
                result.update(status="found", path=hits[0], source="project")
                return result
            result.update(status="ambiguous", source="project", candidates=files,
                          note="the project has %d SVD files and the core does not pick one"
                          % len(files))
            return result

    # 2. the SDK
    sdk = args.sdk or (sdk_from_journal(args.out) if args.out else None) \
        or sdk_from_board_dir(board_dir)
    if not sdk:
        result["note"] = ("no SDK path (give --sdk, or --out with a journal, or a runners.yaml "
                          "whose board_dir is inside an mcuxsdk folder)")
        return result
    root = svd_folders(sdk)
    if root is None:
        result["note"] = "no svd folder in %s" % sdk
        return result
    folders = sorted(n for n in os.listdir(root) if os.path.isdir(os.path.join(root, n)))

    sources = []
    if device:
        sources.append(("device", [device_token(device)]))
    if manifest_part:
        sources.append(("manifest", part_tokens(manifest_part)))
    for label, tokens in sources:
        result["tried"] += tokens
        matched = []
        for token in tokens:
            name = match_folder(token, folders)
            if name and name not in matched:
                matched.append(name)
        if not matched:
            continue
        if len(matched) > 1:
            for name in matched:
                result["candidates"] += list_svd(os.path.join(root, name))
            result.update(status="ambiguous", source="sdk",
                          note="%s names several parts: %s" % (label, ", ".join(matched)))
            return result
        part = matched[0]
        result["part"] = part
        files = list_svd(os.path.join(root, part))
        if not files:
            result["note"] = "the folder %s has no SVD file" % os.path.join(root, part)
            return result
        if len(files) == 1:
            result.update(status="found", path=files[0], source="sdk")
            return result
        hits = pick_by_core(files, core, part)
        if len(hits) == 1:
            result.update(status="found", path=hits[0], source="sdk")
            return result
        result.update(status="ambiguous", source="sdk", candidates=files,
                      note=("%d SVD files for %s; " % (len(files), part)
                            + ("the core %s matches %d of them" % (core, len(hits)) if core
                               else "no core is known (give --core)")))
        return result
    result["note"] = "no folder of %s matches %s" % (root, ", ".join(result["tried"]) or "any part")
    return result


def main(argv=None):
    ap = argparse.ArgumentParser(description="Find the CMSIS-SVD file of the target.")
    ap.add_argument("--runners", default=None, help="runners.yaml of the build")
    ap.add_argument("--device", default=None, help="device name, e.g. MCXN947_M33_0")
    ap.add_argument("--core", default=None, help="core, e.g. cm33_core0")
    ap.add_argument("--manifest", default=None, help="migration_manifest.json (soc_part_number)")
    ap.add_argument("--project", default=None, help="project folder to look in first")
    ap.add_argument("--sdk", default=None, help="SDK root (the folder with svd/ or mcuxsdk/svd)")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT"),
                    help="the ./output folder of the run (journal: SDK path)")
    args = ap.parse_args(argv)
    if not (args.runners or args.device or args.manifest or args.project):
        print("USAGE_ERROR=give at least one of --runners, --device, --manifest, --project")
        return 2
    for name in ("runners", "manifest"):
        path = getattr(args, name)
        if path and not os.path.isfile(path):
            print("USAGE_ERROR=%s file not found: %s" % (name, path))
            return 2

    result = resolve(args)
    print("SVD_PATH=%s" % (os.path.abspath(result["path"]) if result["path"] else "none"))
    print("SVD_STATUS=%s" % result["status"])
    if result["source"]:
        print("SVD_SOURCE=%s" % result["source"])
    if result["part"]:
        print("SVD_PART=%s" % result["part"])
    if result["core"]:
        print("SVD_CORE=%s" % result["core"])
    if result["tried"]:
        print("SVD_TRIED=%s" % ",".join(result["tried"]))
    for index, path in enumerate(result["candidates"], 1):
        print("CANDIDATE[%d]=%s" % (index, os.path.abspath(path)))
    if result["note"]:
        print("SVD_NOTE=%s" % result["note"])
    if result["status"] == "found":
        print("NEXT=call the jlink MCP tool set_svd_path with SVD_PATH")
    elif result["status"] == "ambiguous":
        print("NEXT=do not guess: pick one CANDIDATE with the user, or give --core; "
              "meanwhile use read_memory")
    else:
        print("NEXT=carry on without an SVD file (read_memory shows raw words)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
