#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""inputs_sdk.py - structure index of the EVK SDK (Phase 1, Step 15c).

The SDK is a big tree (tens of thousands of files). Finding the board files, the linker
scripts and the example closest to the target used to mean listing and searching it again
and again. This script walks it once and records STRUCTURE only: paths, names and a few
flags. It never stores the text of an SDK file and never writes into the SDK.

Usage (normally reached as `fpoc.py inputs sdk ...`):
  inputs_sdk.py [--out DIR] build [--sdk DIR]       walk the SDK and write the index
  inputs_sdk.py [--out DIR] status [--verify]       what the index holds, and is it current
  inputs_sdk.py [--out DIR] board [NAME]            boards, or the files and device of one
  inputs_sdk.py [--out DIR] device [NAME] [--core C]  devices, or linker scripts and startup
  inputs_sdk.py [--out DIR] driver [NAME]           peripheral drivers and their files
  inputs_sdk.py [--out DIR] example --board B --find "TEXT" [--any] [--top N]
  inputs_sdk.py [--out DIR] example --path examples/demo_apps/hello_world [--board B]
  inputs_sdk.py [--out DIR] search TEXT             boards, devices, drivers, examples

The SDK folder comes from --sdk, else from the run.init event of the journal in --out. Either
the outer folder (with .west and mcuxsdk) or the inner mcuxsdk folder works.

What is recorded (all paths relative to the SDK root, with forward slashes):
  boards    examples/_boards/<board>: the board files, the cores, the device and part that
            tool_data/boards/<board>.yml names, how many examples have board files
  devices   every folder with a chip.yml under devices/: family, cores, device headers,
            linker scripts and startup files per toolchain, SoC drivers, SVD files
  drivers   drivers/<name>: the fsl_* source and header names
  examples  every example.yml outside _boards: path, names, category, boards, source names,
            the CONFIG_MCUX_COMPONENT_* entries of prj.conf
  names of the components, middleware and rtos folders

SVD files: the device folder is scanned, and svd_find.py of the fpoc-runtime-debug skill is
asked when it is installed (it also knows the <sdk>/svd/<PART> layout).

Output is KEY=VALUE lines. Exit codes: 0 done, 1 nothing found or the index is stale,
2 usage or input problem (not an SDK, no index).
Standard library only. Python 3.8+.
"""
import argparse
import os
import re
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import inputs_index as ii  # noqa: E402

SCHEMA_VERSION = "1.0"
SDK_DIR = "sdk"
INDEX_FILE = "index.json"
EXIT_OK, EXIT_FAIL, EXIT_USAGE = 0, 1, 2

BOARDS_REL = "examples/_boards"
LIST_CAP = 40
SHOW_CAP = 60
FILE_CAP = 80
SOURCE_EXT = (".c", ".cpp", ".cc", ".h", ".hpp", ".s", ".S")
LINKER_DIRS = ("gcc", "iar", "arm")
LINKER_EXT = (".ld", ".icf", ".scf")

say = ii.say


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def clean(text):
    """ASCII only, one line: SDK names can carry odd characters."""
    return str(text).encode("ascii", "replace").decode("ascii").replace("\n", " ").strip()


def sdk_index_dir(out):
    return os.path.join(ii.index_root(out), SDK_DIR)


def index_path(out):
    return os.path.join(sdk_index_dir(out), INDEX_FILE)


def load_sdk_index(out):
    data = ii.read_json(index_path(out))
    if isinstance(data, dict) and isinstance(data.get("boards"), dict):
        return data
    return None


def save_sdk_index(out, idx):
    os.makedirs(sdk_index_dir(out), exist_ok=True)
    idx["schema_version"] = SCHEMA_VERSION
    ii.write_json(index_path(out), idx)


def rel(root, path):
    return os.path.relpath(path, root).replace(os.sep, "/")


def listdir(path):
    try:
        return sorted(os.listdir(path))
    except OSError:
        return []


def isdir(path):
    return os.path.isdir(path)


def read_head(path, limit=200000):
    try:
        with open(path, "rb") as f:
            data = f.read(limit)
    except OSError:
        return ""
    return data.decode("utf-8", "replace")


def tokens(text):
    return [t for t in re.split(r"[^a-z0-9]+", str(text).lower()) if t]


def show_list(items, cap=LIST_CAP):
    items = list(items)
    text = ",".join(clean(i) for i in items[:cap])
    if len(items) > cap:
        text += ",...(+%d)" % (len(items) - cap)
    return text or "-"


# ----------------------------------------------------------------------------
# finding the SDK
# ----------------------------------------------------------------------------
def looks_like_sdk_root(path):
    return isdir(os.path.join(path, "examples")) and isdir(os.path.join(path, "devices"))


def find_sdk_root(given):
    """(root, form, why). root is the folder that holds examples/ and devices/."""
    if not given or not isdir(given):
        return None, "", "the SDK folder does not exist: %s" % given
    given = os.path.abspath(given)
    inner = os.path.join(given, "mcuxsdk")
    if looks_like_sdk_root(inner):
        form = "west_workspace" if isdir(os.path.join(given, ".west")) else "outer_folder"
        return inner, form, ""
    if looks_like_sdk_root(given):
        return given, "mcuxsdk_repo", ""
    return None, "", ("not an MCUXpresso SDK (no examples/ and devices/ in %s or in its mcuxsdk "
                      "folder)" % given)


def sdk_from_journal(out):
    """paths.evk_sdk of the run.init event of the journal in `out`, or None."""
    try:
        import journal
        jr = journal.Journal(out)
        if not jr.exists():
            return None
        events, _problems, _torn = jr.read()
        return (journal.run_paths(events) or {}).get("evk_sdk")
    except Exception:
        return None


def read_version(root):
    values = {}
    for line in read_head(os.path.join(root, "MCUX_VERSION"), 4000).splitlines():
        m = re.match(r"^\s*([A-Z_]+)\s*=\s*(\S+)", line)
        if m:
            values[m.group(1)] = m.group(2)
    parts = [values.get("CURRENT_YEAR"), values.get("VERSION_MAJOR"), values.get("VERSION_MINOR")]
    if all(parts):
        return ".".join(parts)
    return ""


# ----------------------------------------------------------------------------
# parsers (small, text based, no YAML library)
# ----------------------------------------------------------------------------
def parse_example_yml(text):
    """(names, category, boards). boards are 'board@core' strings, unioned over all keys."""
    names, boards = [], []
    category = ""
    in_boards = False
    boards_indent = 0
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        indent = len(line) - len(line.lstrip(" "))
        m = re.match(r"^([A-Za-z0-9_.@+\-]+):\s*$", line)
        if indent == 0 and m:
            names.append(m.group(1))
            in_boards = False
            continue
        if in_boards:
            if indent <= boards_indent:
                in_boards = False
            else:
                m = re.match(r"^\s+-?\s*([A-Za-z0-9_.\-]+(?:@[A-Za-z0-9_.\-]+)?)\s*:", line)
                if m and m.group(1) not in boards:
                    boards.append(m.group(1))
                continue
        if re.match(r"^\s+boards:\s*$", line):
            in_boards = True
            boards_indent = indent
            continue
        m = re.match(r"^\s+category:\s*(.+?)\s*$", line)
        if m and not category:
            category = m.group(1).strip("'\"")
    return names, category, boards


def parse_components(text):
    """CONFIG_MCUX_COMPONENT_<name>=y entries of a prj.conf."""
    found = []
    for line in text.splitlines():
        m = re.match(r"^\s*CONFIG_MCUX_COMPONENT_([A-Za-z0-9_.\-]+)\s*=\s*y\s*$", line)
        if m and m.group(1) not in found:
            found.append(m.group(1))
    return found[:60]


def parse_board_yml(text):
    """(display_name, [(device, part_name)])."""
    display = ""
    m = re.search(r"^\s*display_name:\s*'?([^'\r\n]+)'?", text, re.M)
    if m:
        display = m.group(1).strip()
    parts = []
    for m in re.finditer(r"device:\s*'([^']+)'\s*\r?\n\s*part_name:\s*'([^']+)'", text):
        parts.append((m.group(1), m.group(2)))
    return display, parts


def parse_chip_yml(text):
    info = {}
    for key in ("platform", "series", "family", "subfamily"):
        m = re.search(r"^\s*%s:\s*\"?([^\"\r\n]+?)\"?\s*$" % key, text, re.M)
        if m:
            info[key] = m.group(1).strip()
    return info


# ----------------------------------------------------------------------------
# scanning the SDK
# ----------------------------------------------------------------------------
def scan_boards(root):
    boards = {}
    base = os.path.join(root, BOARDS_REL)
    tool_boards = os.path.join(root, "tool_data", "boards")
    for name in listdir(base):
        bdir = os.path.join(base, name)
        if not isdir(bdir):
            continue
        files, cores, categories = [], [], []
        for entry in listdir(bdir):
            full = os.path.join(bdir, entry)
            if os.path.isfile(full):
                files.append(entry)
            elif isdir(full):
                if os.path.isfile(os.path.join(full, "setting.cmake")):
                    cores.append(entry)
                else:
                    categories.append(entry)
        with_board_files = 0
        for dp, dn, fn in os.walk(bdir):
            dn[:] = [d for d in dn if not d.startswith(".")]
            if "pin_mux.c" in fn:
                with_board_files += 1
        display, parts = "", []
        yml = os.path.join(tool_boards, name + ".yml")
        if os.path.isfile(yml):
            display, parts = parse_board_yml(read_head(yml, 20000))
        boards[name] = {
            "name": name,
            "path": rel(root, bdir),
            "files": files[:FILE_CAP],
            "cores": cores,
            "categories": categories,
            "display_name": display,
            "parts": [{"device": d, "part_name": p} for d, p in parts],
            "examples_with_board_files": with_board_files,
        }
    return boards


def looks_like_svd(path):
    return "<device" in read_head(path, 4096)


def scan_device_dir(root, ddir, name):
    top = listdir(ddir)
    info = {}
    chip = os.path.join(ddir, "chip.yml")
    if os.path.isfile(chip):
        info = parse_chip_yml(read_head(chip, 20000))
    headers = [f for f in top if f.lower().endswith(".h") and os.path.isfile(os.path.join(ddir, f))]
    cores = []
    pat = re.compile(r"^%s_(cm\d+[a-z]*(?:_core\d+)?)\.h$" % re.escape(name), re.I)
    for h in headers:
        m = pat.match(h)
        if m and m.group(1) not in cores:
            cores.append(m.group(1))
    linker, startup = {}, {}
    for tool in LINKER_DIRS:
        tdir = os.path.join(ddir, tool)
        if not isdir(tdir):
            continue
        for f in listdir(tdir):
            path = rel(root, os.path.join(tdir, f))
            low = f.lower()
            if low.endswith(LINKER_EXT):
                linker.setdefault(tool, []).append(path)
            elif "startup" in low and low.endswith(".s"):
                startup.setdefault(tool, []).append(path)
    drivers = []
    ddrv = os.path.join(ddir, "drivers")
    for f in listdir(ddrv):
        if f.lower().startswith("fsl_") and f.lower().endswith((".c", ".h")):
            drivers.append(f)
    svd = []
    for sub in ("", "svd"):
        folder = os.path.join(ddir, sub) if sub else ddir
        for f in listdir(folder):
            full = os.path.join(folder, f)
            if f.lower().endswith((".svd", ".xml")) and os.path.isfile(full) and looks_like_svd(full):
                svd.append(rel(root, full))
    rec = {"name": name, "path": rel(root, ddir), "headers": headers[:LIST_CAP], "cores": cores,
           "linker": linker, "startup": startup, "drivers": drivers[:FILE_CAP], "svd": svd}
    rec.update(info)
    return rec


def scan_devices(root):
    devices = {}
    base = os.path.join(root, "devices")
    for dp, dn, fn in os.walk(base):
        dn[:] = sorted(d for d in dn if not d.startswith("."))
        if "chip.yml" in fn:
            name = os.path.basename(dp)
            devices[name] = scan_device_dir(root, dp, name)
            dn[:] = []
    return devices


def scan_drivers(root):
    drivers = {}
    base = os.path.join(root, "drivers")
    for name in listdir(base):
        ddir = os.path.join(base, name)
        if not isdir(ddir):
            continue
        files = [f for f in listdir(ddir)
                 if f.lower().startswith("fsl_") and f.lower().endswith((".c", ".h"))]
        drivers[name] = {"name": name, "path": rel(root, ddir), "files": files[:FILE_CAP]}
    return drivers


def scan_examples(root):
    examples = []
    base = os.path.join(root, "examples")
    for dp, dn, fn in os.walk(base):
        dn[:] = sorted(d for d in dn if d != "_boards" and not d.startswith("."))
        if "example.yml" not in fn:
            continue
        names, category, boards = parse_example_yml(read_head(os.path.join(dp, "example.yml"), 60000))
        comps = []
        if "prj.conf" in fn:
            comps = parse_components(read_head(os.path.join(dp, "prj.conf"), 20000))
        sources = [f for f in sorted(fn) if f.endswith(SOURCE_EXT)]
        examples.append({
            "path": rel(root, dp), "names": names, "category": category, "boards": boards,
            "sources": sources[:20], "components": comps,
            "readme": any(f.lower() == "readme.md" for f in fn),
        })
    return examples


def scan_names(root, sub):
    return [n for n in listdir(os.path.join(root, sub)) if isdir(os.path.join(root, sub, n))]


def scan_sdk(root):
    t0 = time.time()
    idx = {
        "boards": scan_boards(root),
        "devices": scan_devices(root),
        "drivers": scan_drivers(root),
        "examples": scan_examples(root),
        "components": scan_names(root, "components"),
        "middleware": scan_names(root, "middleware"),
        "rtos": scan_names(root, "rtos"),
    }
    idx["scan_seconds"] = round(time.time() - t0, 1)
    return idx


def counts_of(idx):
    return {"boards": len(idx["boards"]), "devices": len(idx["devices"]),
            "drivers": len(idx["drivers"]), "examples": len(idx["examples"]),
            "components": len(idx["components"]), "middleware": len(idx["middleware"]),
            "rtos": len(idx["rtos"])}


def counts_line(idx):
    c = idx.get("counts") or counts_of(idx)
    return "boards:%d devices:%d drivers:%d examples:%d" % (
        c["boards"], c["devices"], c["drivers"], c["examples"])


# ----------------------------------------------------------------------------
# hooks for journal.py (brief and resume)
# ----------------------------------------------------------------------------
def brief_line(out):
    """One line for `journal.py brief`: what the SDK index holds (or 'none')."""
    idx = load_sdk_index(out)
    if idx is None:
        return "SDK_INDEX=none"
    return "SDK_INDEX=%s version=%s root=%s" % (counts_line(idx), idx.get("version") or "unknown",
                                                 clean(idx.get("root", "")))


def drift_warnings(out):
    """Warnings (never blocks): the indexed SDK is gone or its version changed."""
    idx = load_sdk_index(out)
    if idx is None:
        return []
    root = idx.get("root") or ""
    if not root or not isdir(root):
        return ["the indexed SDK folder is gone: %s. Run 'fpoc.py inputs sdk build' again" % root]
    now = read_version(root)
    if now != (idx.get("version") or ""):
        return ["the SDK version changed since it was indexed (%s -> %s). Run 'fpoc.py inputs sdk "
                "build' again" % (idx.get("version") or "unknown", now or "unknown")]
    return []


# ----------------------------------------------------------------------------
# lookups
# ----------------------------------------------------------------------------
def need_index(args):
    idx = load_sdk_index(args.out)
    if idx is None:
        say("ERROR[NO_SDK_INDEX]: no SDK index in %s; run 'fpoc.py inputs sdk build --sdk <folder>'"
            % sdk_index_dir(args.out))
        return None
    return idx


def pick_name(table, name):
    """(key, candidates): exact (case-insensitive), else a single prefix or substring match."""
    low = str(name).lower()
    for key in table:
        if key.lower() == low:
            return key, []
    near = [k for k in table if k.lower().startswith(low)] or [k for k in table if low in k.lower()]
    if len(near) == 1:
        return near[0], []
    return None, sorted(near)[:15]


def part_device(part_device_name, devices):
    """The device record for a part such as MCXN947 or MCXN947VDF: exact, else longest prefix."""
    best = None
    token = str(part_device_name).upper()
    for name in devices:
        up = name.upper()
        if token == up or token.startswith(up):
            if best is None or len(name) > len(best):
                best = name
    return best


def svd_lookup(idx, device, core=None):
    """Ask svd_find.py of the fpoc-runtime-debug skill; it also knows the <sdk>/svd layout."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.join(os.path.dirname(os.path.dirname(here)), "fpoc-runtime-debug", "scripts")
    if not os.path.isfile(os.path.join(scripts, "svd_find.py")):
        return {"status": "unavailable", "note": "the fpoc-runtime-debug skill was not found"}
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import svd_find
        ns = argparse.Namespace(runners=None, device=device, core=core, manifest=None,
                                project=None, sdk=idx.get("given") or idx.get("root"), out=None)
        res = svd_find.resolve(ns)
    except Exception as exc:
        return {"status": "unavailable", "note": "svd_find.py failed: %s" % exc}
    return {"status": res.get("status"), "path": res.get("path"), "note": res.get("note", ""),
            "candidates": res.get("candidates", [])}


def print_device_detail(idx, dev, core=None, prefix=""):
    say("%sDEVICE=%s path=%s family=%s series=%s" % (
        prefix, dev["name"], dev["path"], dev.get("family") or "-", dev.get("series") or "-"))
    say("%sDEVICE_CORES=%s" % (prefix, show_list(dev.get("cores") or [])))
    want = (core or "").lower()
    n = 0
    for tool in LINKER_DIRS:
        for path in dev.get("linker", {}).get(tool, []):
            if want and want not in os.path.basename(path).lower():
                continue
            n += 1
            if n <= SHOW_CAP:
                say("%sLINKER[%d]=%s toolchain=%s" % (prefix, n, path, tool))
    if n > SHOW_CAP:
        say("%sLINKER_MORE=%d" % (prefix, n - SHOW_CAP))
    n = 0
    for tool in LINKER_DIRS:
        for path in dev.get("startup", {}).get(tool, []):
            if want and want not in os.path.basename(path).lower():
                continue
            n += 1
            if n <= SHOW_CAP:
                say("%sSTARTUP[%d]=%s toolchain=%s" % (prefix, n, path, tool))
    say("%sDEVICE_HEADERS=%s" % (prefix, show_list(dev.get("headers") or [], 12)))
    say("%sSOC_DRIVERS=%s" % (prefix, show_list(dev.get("drivers") or [], 20)))
    if dev.get("svd"):
        for i, p in enumerate(dev["svd"], 1):
            say("%sSVD_IN_DEVICE[%d]=%s" % (prefix, i, p))
    res = svd_lookup(idx, dev["name"], core)
    say("%sSVD_STATUS=%s" % (prefix, res["status"]))
    if res.get("path"):
        say("%sSVD_PATH=%s" % (prefix, os.path.abspath(res["path"])))
    if res.get("note"):
        say("%sSVD_NOTE=%s" % (prefix, clean(res["note"])))


def cmd_build(args):
    given = args.sdk or sdk_from_journal(args.out)
    if not given:
        say("ERROR[NO_SDK]: give --sdk <folder>, or run it where the journal in --out names the "
            "EVK SDK")
        return EXIT_USAGE
    root, form, why = find_sdk_root(given)
    if root is None:
        say("ERROR[NOT_AN_SDK]: %s" % why)
        return EXIT_USAGE
    say("SDK_GIVEN=%s" % clean(os.path.abspath(given)))
    say("SDK_ROOT=%s" % clean(root))
    say("SDK_FORM=%s" % form)
    say("SCANNING=boards, devices, drivers, examples (structure only, nothing is read in full)")
    idx = scan_sdk(root)
    idx.update({"root": root, "given": os.path.abspath(given), "form": form,
                "version": read_version(root), "built": ii.now(), "counts": counts_of(idx)})
    save_sdk_index(args.out, idx)
    say("SDK_VERSION=%s" % (idx["version"] or "unknown"))
    say("SDK_COUNTS=%s components:%d middleware:%d rtos:%d" % (
        counts_line(idx), len(idx["components"]), len(idx["middleware"]), len(idx["rtos"])))
    say("SDK_SCAN_SECONDS=%s" % idx["scan_seconds"])
    warns = []
    if not idx["boards"]:
        warns.append("no board folder under %s" % BOARDS_REL)
    if not idx["devices"]:
        warns.append("no device folder with a chip.yml under devices/")
    if not idx["examples"]:
        warns.append("no example.yml under examples/")
    for board in idx["boards"].values():
        for p in board["parts"]:
            if part_device(p["device"], idx["devices"]) is None:
                warns.append("board %s names the device %s, which has no folder under devices/"
                             % (board["name"], p["device"]))
    for w in warns[:20]:
        say("WARN: %s" % clean(w))
    say("SDK_INDEX_RESULT=%s" % ("warn" if warns else "pass"))
    say("INDEX_FILE=%s" % clean(index_path(args.out)))
    say("NEXT=fpoc.py inputs sdk board <name>, device <name>, example --board <name> --find \"<words>\"")
    return EXIT_OK


def cmd_status(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    say("SDK_INDEX=present built=%s" % idx.get("built", "?"))
    say("SDK_ROOT=%s" % clean(idx.get("root", "")))
    say("SDK_FORM=%s" % idx.get("form", "?"))
    say("SDK_VERSION=%s" % (idx.get("version") or "unknown"))
    say("SDK_COUNTS=%s components:%d middleware:%d rtos:%d" % (
        counts_line(idx), len(idx.get("components", [])), len(idx.get("middleware", [])),
        len(idx.get("rtos", []))))
    stale = drift_warnings(args.out)
    for w in stale:
        say("STALE: %s" % clean(w))
    if args.verify and not stale:
        fresh = counts_of(scan_sdk(idx["root"]))
        old = idx.get("counts") or counts_of(idx)
        diff = [k for k in fresh if fresh[k] != old.get(k)]
        for k in diff:
            say("STALE: %s changed since the index was built (%s -> %s)" % (k, old.get(k), fresh[k]))
        stale = stale + diff
    say("SDK_INDEX_CURRENT=%s" % ("no" if stale else "yes"))
    return EXIT_FAIL if stale else EXIT_OK


def cmd_board(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    boards = idx["boards"]
    if not args.name:
        for i, name in enumerate(sorted(boards), 1):
            b = boards[name]
            parts = ",".join("%s/%s" % (p["device"], p["part_name"]) for p in b["parts"]) or "-"
            say("BOARD[%d]=%s parts=%s cores=%s examples_with_board_files=%d" % (
                i, name, parts, show_list(b["cores"], 6), b["examples_with_board_files"]))
        say("BOARD_COUNT=%d" % len(boards))
        return EXIT_OK if boards else EXIT_FAIL
    key, near = pick_name(boards, args.name)
    if key is None:
        say("BOARD_NOT_FOUND=%s%s" % (args.name, (" (similar: %s)" % ", ".join(near)) if near else ""))
        return EXIT_FAIL
    b = boards[key]
    say("BOARD=%s path=%s" % (key, b["path"]))
    say("BOARD_DISPLAY_NAME=%s" % clean(b.get("display_name") or "-"))
    say("BOARD_CORES=%s" % show_list(b["cores"]))
    say("BOARD_CATEGORIES=%s" % show_list(b["categories"]))
    say("BOARD_EXAMPLES_WITH_BOARD_FILES=%d" % b["examples_with_board_files"])
    for i, f in enumerate(b["files"], 1):
        say("BOARD_FILE[%d]=%s/%s" % (i, b["path"], f))
    shown = set()
    for p in b["parts"]:
        say("BOARD_PART=%s device=%s" % (p["part_name"], p["device"]))
        dname = part_device(p["device"], idx["devices"])
        if dname is None:
            say("DEVICE_NOT_FOUND=%s (no folder with a chip.yml)" % p["device"])
            continue
        if dname not in shown:
            shown.add(dname)
            print_device_detail(idx, idx["devices"][dname], args.core)
    if not b["parts"]:
        say("BOARD_NOTE=tool_data/boards/%s.yml names no device; use 'device <name>'" % key)
    return EXIT_OK


def cmd_device(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    devices = idx["devices"]
    if not args.name:
        for i, name in enumerate(sorted(devices), 1):
            d = devices[name]
            say("DEVICE[%d]=%s family=%s cores=%s linker_scripts=%d" % (
                i, name, d.get("family") or "-", show_list(d.get("cores") or [], 4),
                sum(len(v) for v in d.get("linker", {}).values())))
        say("DEVICE_COUNT=%d" % len(devices))
        return EXIT_OK if devices else EXIT_FAIL
    key, near = pick_name(devices, args.name)
    if key is None:
        name = part_device(args.name, devices)
        key, near = (name, []) if name else (None, near)
    if key is None:
        say("DEVICE_NOT_FOUND=%s%s" % (args.name, (" (similar: %s)" % ", ".join(near)) if near else ""))
        return EXIT_FAIL
    print_device_detail(idx, devices[key], args.core)
    return EXIT_OK


def cmd_driver(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    drivers = idx["drivers"]
    if not args.name:
        say("DRIVER_COUNT=%d" % len(drivers))
        say("DRIVERS=%s" % show_list(sorted(drivers), 400))
        return EXIT_OK if drivers else EXIT_FAIL
    key, near = pick_name(drivers, args.name)
    if key is None:
        if near:
            say("DRIVER_AMBIGUOUS=%s (several match: %s)" % (args.name, ", ".join(near)))
        else:
            say("DRIVER_NOT_FOUND=%s" % args.name)
        return EXIT_FAIL
    d = drivers[key]
    say("DRIVER=%s path=%s" % (key, d["path"]))
    for i, f in enumerate(d["files"], 1):
        say("DRIVER_FILE[%d]=%s/%s" % (i, d["path"], f))
    used = [e["path"] for e in idx["examples"] if key in e.get("components", [])
            or ("driver." + key) in e.get("components", [])]
    say("DRIVER_USED_BY_EXAMPLES=%d" % len(used))
    for i, p in enumerate(used[:10], 1):
        say("DRIVER_EXAMPLE[%d]=%s" % (i, p))
    return EXIT_OK


def board_dir_of(idx, board, example_path):
    sub = example_path[len("examples/"):] if example_path.startswith("examples/") else example_path
    return os.path.join(idx["root"], BOARDS_REL.replace("/", os.sep), board, sub.replace("/", os.sep))


def supports(idx, ex, board):
    for b in ex.get("boards", []):
        if b.split("@")[0].lower() == board.lower():
            return True
    return isdir(board_dir_of(idx, board, ex["path"]))


def example_score(ex, toks):
    segs = set(tokens(ex["path"]))
    names = set(tokens(" ".join(ex["names"])))
    comps = " ".join(ex.get("components", [])).lower()
    comp_t = set(tokens(comps))
    srcs = " ".join(ex.get("sources", [])).lower()
    path_l = ex["path"].lower()
    score = missed = 0
    for t in toks:
        if t in segs:
            s = 4
        elif t in names or t in comp_t:
            s = 3
        elif t in path_l:
            s = 2
        elif t in srcs or t in comps:
            s = 1
        else:
            s = 0
        if s == 0:
            missed += 1
        score += s
    return score, missed


def print_example(n, idx, ex, board, score=None):
    head = "EXAMPLE[%d]=%s" % (n, ex["path"]) if n else "EXAMPLE=%s" % ex["path"]
    if score is not None:
        head += " score=%d" % score
    say(head)
    say("  names=%s category=%s boards=%s" % (show_list(ex["names"], 4), clean(ex["category"] or "-"),
                                              show_list(ex["boards"], 4)))
    say("  components=%s sources=%s" % (show_list(ex["components"], 8), show_list(ex["sources"], 6)))
    if board:
        bdir = board_dir_of(idx, board, ex["path"])
        files = [f for f in listdir(bdir) if os.path.isfile(os.path.join(bdir, f))]
        cores = [f for f in listdir(bdir) if isdir(os.path.join(bdir, f))]
        say("  board_dir=%s" % rel(idx["root"], bdir) if isdir(bdir) else "  board_dir=none")
        say("  board_files=%s cores=%s" % (show_list(files, 12), show_list(cores, 4)))


def cmd_example(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    examples = idx["examples"]
    board = None
    if args.board:
        board, near = pick_name(idx["boards"], args.board)
        if board is None:
            say("BOARD_NOT_FOUND=%s%s" % (args.board, (" (similar: %s)" % ", ".join(near)) if near else ""))
            return EXIT_FAIL
    if args.path:
        want = args.path.strip().replace("\\", "/").strip("/")
        hit = next((e for e in examples if e["path"].lower() == want.lower()), None)
        if hit is None:
            say("EXAMPLE_NOT_FOUND=%s" % args.path)
            return EXIT_FAIL
        print_example(0, idx, hit, board)
        have = [b for b in sorted(idx["boards"]) if isdir(board_dir_of(idx, b, hit["path"]))]
        say("EXAMPLE_BOARDS_WITH_FILES=%s" % show_list(have, 30))
        return EXIT_OK
    if not args.find:
        say("ERROR[USAGE]: give --find \"<words>\" or --path <example path>")
        return EXIT_USAGE
    toks = tokens(args.find)
    if not toks:
        say("ERROR[USAGE]: --find has no words")
        return EXIT_USAGE
    hits = []
    for ex in examples:
        score, missed = example_score(ex, toks)
        if score == 0 or (missed and not args.any):
            continue
        if board and not supports(idx, ex, board):
            continue
        hits.append((-score, len(ex["path"]), ex["path"], ex))
    hits.sort(key=lambda h: h[:3])
    say("EXAMPLE_MATCHES=%d%s" % (len(hits), (" board=%s" % board) if board else ""))
    for n, (neg, _len, _p, ex) in enumerate(hits[:max(1, args.top)], 1):
        print_example(n, idx, ex, board, -neg)
    if not hits:
        say("NEXT=no example matches all words; try fewer words, --any, or 'driver <name>'")
        return EXIT_FAIL
    say("NEXT=confirm the board and example with mcuxpresso_listSupportedExamples before importing")
    return EXIT_OK


def cmd_search(args):
    idx = need_index(args)
    if idx is None:
        return EXIT_USAGE
    toks = tokens(args.text)
    if not toks:
        say("ERROR[USAGE]: give some words to search for")
        return EXIT_USAGE

    def hit(text):
        low = text.lower()
        return all(t in low for t in toks)

    found = 0
    for kind, table in (("BOARD", idx["boards"]), ("DEVICE", idx["devices"]), ("DRIVER", idx["drivers"])):
        for name in sorted(table):
            if hit(name):
                found += 1
                if found <= args.top:
                    say("%s=%s path=%s" % (kind, name, table[name]["path"]))
    for kind, names in (("COMPONENT", idx["components"]), ("MIDDLEWARE", idx["middleware"]),
                        ("RTOS", idx["rtos"])):
        for name in names:
            if hit(name):
                found += 1
                if found <= args.top:
                    say("%s=%s" % (kind, name))
    shown = 0
    for ex in idx["examples"]:
        if hit(ex["path"] + " " + " ".join(ex["names"]) + " " + " ".join(ex["components"])):
            found += 1
            shown += 1
            if found <= args.top:
                say("EXAMPLE=%s boards=%s" % (ex["path"], show_list(ex["boards"], 3)))
    say("SEARCH_HITS=%d" % found)
    if found > args.top:
        say("SEARCH_MORE=%d (raise --top)" % (found - args.top))
    return EXIT_OK if found else EXIT_FAIL


# ----------------------------------------------------------------------------
# command line
# ----------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(prog="inputs_sdk.py", description=__doc__.split("\n")[0])
    ap.add_argument("--out", default="output", help="output folder of the run (default ./output)")
    sub = ap.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("build", help="walk the SDK and write the structure index")
    b.add_argument("--sdk", default=None, help="SDK folder (default: the one in the journal)")
    s = sub.add_parser("status", help="what the index holds and whether it is current")
    s.add_argument("--verify", action="store_true", help="walk the SDK again and compare counts")
    bd = sub.add_parser("board", help="list the boards, or show one")
    bd.add_argument("name", nargs="?")
    bd.add_argument("--core", default=None, help="only linker and startup files of this core")
    dv = sub.add_parser("device", help="list the devices, or show one")
    dv.add_argument("name", nargs="?")
    dv.add_argument("--core", default=None, help="only linker and startup files of this core")
    dr = sub.add_parser("driver", help="list the drivers, or show one")
    dr.add_argument("name", nargs="?")
    ex = sub.add_parser("example", help="find the example closest to a description, or show one")
    ex.add_argument("--board", default=None)
    ex.add_argument("--find", default=None, help="words; all must match (see --any)")
    ex.add_argument("--any", action="store_true", help="any word may match")
    ex.add_argument("--path", default=None, help="an example path, e.g. examples/demo_apps/hello_world")
    ex.add_argument("--top", type=int, default=8)
    se = sub.add_parser("search", help="find boards, devices, drivers, components and examples")
    se.add_argument("text")
    se.add_argument("--top", type=int, default=30)
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    args = build_parser().parse_args(argv)
    handler = {"build": cmd_build, "status": cmd_status, "board": cmd_board, "device": cmd_device,
               "driver": cmd_driver, "example": cmd_example, "search": cmd_search}[args.cmd]
    return handler(args)


if __name__ == "__main__":
    sys.exit(main())
