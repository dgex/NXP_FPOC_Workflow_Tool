#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""init_config.py - find, draft, write and use the migration config (Step 14 of the plan).

Reached through `bm.py config ...`. The script never calls an MCP server: the agent calls
the MCUXpresso tools, saves their JSON results to a file, and passes that file in. It never
writes into the source project or into a documentation folder; the only file it creates
is the config (plus its .bak or .new copy) in the workspace root.

Commands
  find       [--config PATH] [--project PATH] [--workspace DIR]
      Where is migration_config.json? Order: the path given, the project location, the
      workspace root; no recursive search. Prints CONFIG_FOUND=<path>|none|ambiguous,
      CONFIG_CANDIDATES=<n>, CONFIG_STATUS=complete|incomplete|invalid|none|ambiguous,
      CONFIG_SHA256=, MISSING_REQUIRED=, INVALID_PATHS=.
  draft      [--workspace DIR] [--source-project DIR] [--board TEXT] [--demo-name TEXT]
             [--detected FILE] [--out FILE]
      Build a draft config from a one-level scan of the workspace root, the MCUXpresso
      lists in --detected (keys toolchains, repositories, providers), PATH and the Config
      Tools lookup. Every value carries a provenance (user, detected, derived, default).
      Values that cannot be determined are left out and listed as questions. No path is
      invented. With --out the draft JSON goes to that file and a table is printed;
      without it the JSON is printed.
  write      --draft FILE --dest DIR [--update] [--set KEY=VALUE ...]
      Validate the confirmed draft (schema when jsonschema is present, hand checks
      always; required inputs; every path exists) and write migration_config.json into
      DIR. Never overwrites: with --update the draft is merged into the existing file
      and the old one is kept as .bak. An existing file that is not valid JSON is not
      touched; the draft goes to migration_config.new.json instead.
  sdk-check  (--config FILE | --sdk DIR) [--repos FILE] [--workspace DIR]
      Compare inputs.evk_sdk with the repositories registered with the MCUXpresso
      extension. Prints SDK_STATE=registered|local_unregistered|archive|missing|not_sdk|
      local_unchecked and SDK_ACTION=none|install_local_repo|install_local_archive|
      offer_download|ask|warn_no_mcp.

Exit codes: 0 ok, 1 a check or a write was refused, 2 usage.
Standard library only (jsonschema is used when it is installed).
"""
import argparse
import hashlib
import io
import json
import os
import re
import shutil
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import load_config  # noqa: E402

CONFIG_NAME = "migration_config.json"
NEW_NAME = "migration_config.new.json"
SCHEMA_PATH = os.path.join(HERE, "..", "references", "migration_config.schema.json")
TOP_KEYS = ("project", "inputs", "tools", "memory", "index", "env", "guidelines",
            "additional_hardware")
SCAN_FILE_CAP = 3000          # files looked at per folder of the workspace scan
SCAN_SKIP_DIRS = {"node_modules", "__pycache__", "output"}
SOURCE_EXT = {".c", ".h", ".cpp", ".hpp", ".cc", ".cxx", ".s", ".asm", ".ld", ".lds", ".py",
              ".ino", ".ioc", ".mex", ".dts", ".dtsi", ".overlay", ".cmake", ".rs"}
SOURCE_NAMES = {"cmakelists.txt", "makefile", "sdkconfig", "pins_arduino.h", "platformio.ini"}
DOC_EXT = {".pdf", ".doc", ".docx", ".xls", ".xlsx", ".ppt", ".pptx", ".htm", ".html", ".csv",
           ".rtf", ".odt", ".chm"}
ARCHIVE_RE = re.compile(r"\.(zip|tar|tgz|tar\.gz|tar\.xz|tar\.bz2)$", re.I)
SOURCE_CONFIG_PATTERNS = ("*.ioc", "*.dts", "*.dtsi", "*.overlay", "sdkconfig", "*.mex",
                          "pins_arduino.h", "*.map")
SOURCE_CONFIG_DEPTH = 4
ROLE_TOKENS = {
    "source": {"source", "src", "origin", "original", "from", "old"},
    "target": {"target", "tgt", "dest", "destination", "new", "evk"},
    "hardware": {"lcd", "shield", "click", "breakout", "module", "display", "sensor", "hw",
                 "hardware", "other", "accessory", "attached"},
}
NXP_NAME_RE = re.compile(r"(mcx|frdm|lpc\d|imx|rt1\d{3}|rt6\d{2}|kinetis|nxp|evk|s32[kgr])", re.I)
TOOLCHAIN_NAME_RE = re.compile(r"^arm gnu toolchain", re.I)
DEFAULT_DEMO = "migration"


# --------------------------------------------------------------------------
# small helpers
# --------------------------------------------------------------------------
def say(text="", err=False):
    stream = sys.stderr if err else sys.stdout
    line = text + "\n"
    try:
        stream.write(line)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write(line.encode(enc, "replace").decode(enc, "replace"))
    stream.flush()


def fwd(path):
    """A path with forward slashes: valid on every platform and easy to read in JSON."""
    return str(path).replace("\\", "/")


def norm(path):
    return os.path.normcase(os.path.realpath(path))


def sha256_file(path):
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def clean(text):
    return str(text).replace("|", "/").replace("\r", " ").replace("\n", " ")


def is_inside(child, parent):
    c, p = norm(child), norm(parent)
    return c == p or c.startswith(p.rstrip(os.sep) + os.sep)


def read_json(path):
    """(data, error). The error is a short text, or None."""
    try:
        with io.open(path, "r", encoding="utf-8") as f:
            return json.load(f), None
    except (OSError, ValueError) as exc:
        return None, "%s: %s" % (path, exc)


def version_tuple(text):
    nums = re.findall(r"\d+", str(text or ""))
    return tuple(int(n) for n in nums[:4])


def is_store_stub(path):
    """The Windows Store launcher python.exe in WindowsApps: not a real interpreter."""
    low = fwd(path).lower()
    return "/windowsapps/" in low


# --------------------------------------------------------------------------
# the config file: read, check
# --------------------------------------------------------------------------
def check_paths(cfg):
    """Names (dotted) of the provided paths that do not exist."""
    bad = []
    inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), dict) else {}
    for key in load_config.INPUT_KEYS:
        val = inputs.get(key)
        if val and not os.path.exists(str(val)):
            bad.append("inputs." + key)
    tools = cfg.get("tools") if isinstance(cfg.get("tools"), dict) else {}
    for key in load_config.TOOL_KEYS:
        val = tools.get(key)
        if val and not os.path.exists(str(val)):
            bad.append("tools." + key)
    hw = cfg.get("additional_hardware")
    if isinstance(hw, list):
        for i, item in enumerate(hw):
            if isinstance(item, dict) and item.get("docs") and not os.path.exists(str(item["docs"])):
                bad.append("additional_hardware[%d].docs" % i)
    gl = cfg.get("guidelines")
    if isinstance(gl, dict) and isinstance(gl.get("files"), list):
        for i, p in enumerate(gl["files"]):
            if p and not os.path.isfile(str(p)):
                bad.append("guidelines.files[%d]" % i)
    mem = cfg.get("memory")
    if isinstance(mem, dict) and mem.get("repo_path") and not os.path.isdir(str(mem["repo_path"])):
        bad.append("memory.repo_path")
    return bad


def hand_check(cfg):
    """Type checks that do not need jsonschema. Returns a list of problem texts."""
    problems = []
    if not isinstance(cfg, dict):
        return ["the config root must be a JSON object"]
    for key in cfg:
        if key not in TOP_KEYS:
            problems.append("unknown top-level key '%s'" % key)
    for key in ("project", "inputs", "tools", "memory", "index", "env", "guidelines"):
        if key in cfg and not isinstance(cfg[key], dict):
            problems.append("'%s' must be an object" % key)
    for key in ("inputs", "tools", "env"):
        block = cfg.get(key)
        if isinstance(block, dict):
            for k, v in block.items():
                if not isinstance(v, str):
                    problems.append("%s.%s must be a string" % (key, k))
    proj = cfg.get("project")
    if isinstance(proj, dict):
        if "demo_name" in proj and not isinstance(proj["demo_name"], str):
            problems.append("project.demo_name must be a string")
        if "target_is_evk" in proj and not isinstance(proj["target_is_evk"], bool):
            problems.append("project.target_is_evk must be true or false")
    mem = cfg.get("memory")
    if isinstance(mem, dict):
        if "enabled" in mem and not isinstance(mem["enabled"], bool):
            problems.append("memory.enabled must be true or false")
        if mem.get("publish") not in (None, "branch", "off"):
            problems.append("memory.publish must be 'branch' or 'off'")
    hw = cfg.get("additional_hardware")
    if "additional_hardware" in cfg:
        if not isinstance(hw, list):
            problems.append("additional_hardware must be a list")
        else:
            for i, item in enumerate(hw):
                if not isinstance(item, dict) or not item.get("name"):
                    problems.append("additional_hardware[%d] needs a name" % i)
    return problems


def schema_errors(cfg):
    """The jsonschema errors as texts, or None when jsonschema or the schema is not there."""
    try:
        from jsonschema import Draft7Validator
    except ImportError:
        return None
    try:
        with io.open(SCHEMA_PATH, "r", encoding="utf-8") as f:
            schema = json.load(f)
        errs = sorted(Draft7Validator(schema).iter_errors(cfg), key=lambda e: list(e.absolute_path))
    except Exception:  # noqa: BLE001 - a broken schema must not stop a write
        return None
    return ["%s: %s" % ("/".join(str(p) for p in e.absolute_path) or "(root)", e.message)
            for e in errs]


def config_state(cfg):
    """(missing_required, invalid_paths, type_problems) of a parsed config."""
    inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), dict) else {}
    missing = ["inputs." + k for k in load_config.REQUIRED_INPUTS if not inputs.get(k)]
    return missing, check_paths(cfg), hand_check(cfg)


def config_status(path):
    """(status, problems, cfg). status: complete | incomplete | invalid."""
    cfg, err = read_json(path)
    if err:
        return "invalid", [err], None
    if not isinstance(cfg, dict):
        return "invalid", ["%s: the root must be a JSON object" % path], None
    missing, bad, types = config_state(cfg)
    problems = (["missing required field %s" % m for m in missing]
                + ["path does not exist: %s" % b for b in bad] + types)
    return ("incomplete" if problems else "complete"), problems, cfg


# --------------------------------------------------------------------------
# find
# --------------------------------------------------------------------------
def project_folder(project):
    if not project:
        return None
    if os.path.isdir(project):
        return project
    if os.path.isfile(project):
        return os.path.dirname(os.path.abspath(project))
    return None


def find_config(config_arg=None, project=None, workspace=None):
    """Look for migration_config.json: the given path, then the project location, then the
    workspace root. No recursive search. Returns a dict with keys path, candidates,
    ambiguous, given_missing."""
    out = {"path": None, "candidates": [], "ambiguous": False, "given_missing": None}
    if config_arg:
        hit = None
        if os.path.isfile(config_arg):
            hit = config_arg
        elif os.path.isdir(config_arg) and os.path.isfile(os.path.join(config_arg, CONFIG_NAME)):
            hit = os.path.join(config_arg, CONFIG_NAME)
        if hit:
            out["path"] = hit
            out["candidates"] = [hit]
            return out
        out["given_missing"] = config_arg
    seen = set()
    for folder in (project_folder(project), workspace):
        if not folder:
            continue
        cand = os.path.join(folder, CONFIG_NAME)
        if os.path.isfile(cand) and norm(cand) not in seen:
            seen.add(norm(cand))
            out["candidates"].append(cand)
    if len(out["candidates"]) == 1:
        out["path"] = out["candidates"][0]
    elif len(out["candidates"]) > 1:
        out["ambiguous"] = True
    return out


def cmd_find(args):
    workspace = os.path.abspath(args.workspace or os.getcwd())
    res = find_config(args.config, args.project, workspace)
    if res["given_missing"]:
        say("CONFIG_GIVEN_MISSING=%s" % res["given_missing"])
    say("CONFIG_CANDIDATES=%d" % len(res["candidates"]))
    for i, c in enumerate(res["candidates"], start=1):
        say("CONFIG_CANDIDATE_%d=%s" % (i, c))
    if res["ambiguous"]:
        say("CONFIG_FOUND=ambiguous")
        say("CONFIG_STATUS=ambiguous")
        say("Two different migration_config.json files exist. Ask the user which one to use; "
            "never merge them.")
        return 0
    if not res["path"]:
        say("CONFIG_FOUND=none")
        say("CONFIG_STATUS=none")
        return 0
    status, problems, cfg = config_status(res["path"])
    say("CONFIG_FOUND=%s" % res["path"])
    say("CONFIG_STATUS=%s" % status)
    say("CONFIG_SHA256=%s" % sha256_file(res["path"]))
    if cfg is not None:
        missing, bad, _types = config_state(cfg)
        say("MISSING_REQUIRED=%s" % ",".join(missing))
        say("INVALID_PATHS=%s" % ",".join(bad))
    for i, p in enumerate(problems, start=1):
        say("CONFIG_PROBLEM_%d=%s" % (i, p))
    return 0


# --------------------------------------------------------------------------
# workspace scan (one level deep)
# --------------------------------------------------------------------------
def sdk_form(path):
    """'west_workspace' (.west + mcuxsdk), 'mcuxsdk_repo' (west.yml + examples + devices), or ''."""
    if os.path.isdir(os.path.join(path, ".west")) and os.path.isdir(os.path.join(path, "mcuxsdk")):
        return "west_workspace"
    if (os.path.isfile(os.path.join(path, "west.yml"))
            and os.path.isdir(os.path.join(path, "examples"))
            and os.path.isdir(os.path.join(path, "devices"))):
        return "mcuxsdk_repo"
    return ""


def count_files(path):
    """(n_source, n_doc, doc_names, truncated). Walks at most SCAN_FILE_CAP files."""
    n_src = n_doc = total = 0
    docs = []
    for root, dirs, files in os.walk(path):
        dirs[:] = sorted(d for d in dirs if d not in SCAN_SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            total += 1
            if total > SCAN_FILE_CAP:
                return n_src, n_doc, docs, True
            low = name.lower()
            ext = os.path.splitext(low)[1]
            if ext in SOURCE_EXT or low in SOURCE_NAMES:
                n_src += 1
            elif ext in DOC_EXT:
                n_doc += 1
                if len(docs) < 200:
                    docs.append(name)
    return n_src, n_doc, docs, False


def folder_tokens(name):
    return set(t for t in re.split(r"[^a-z0-9]+", name.lower()) if t)


def docs_role(name, doc_names):
    """(role, why) for a documentation folder. role: source | target | hardware | unknown."""
    tokens = folder_tokens(name)
    for role in ("source", "target", "hardware"):
        if tokens & ROLE_TOKENS[role]:
            return role, "folder name '%s'" % name
    if any(NXP_NAME_RE.search(n) for n in doc_names):
        return "target", "file names look like NXP documents"
    return "unknown", ""


def find_tables(folder):
    """(netlists, boms, has_pdf) of a documentation folder: the files that are netlists or
    BOMs by content, and whether a PDF is there. Reads only; walks at most SCAN_FILE_CAP files."""
    nets, boms, has_pdf = [], [], False
    try:
        import inputs_tables
    except ImportError:
        return nets, boms, has_pdf
    total = 0
    for root, dirs, files in os.walk(folder):
        dirs[:] = sorted(d for d in dirs if d not in SCAN_SKIP_DIRS and not d.startswith("."))
        for name in sorted(files):
            total += 1
            if total > SCAN_FILE_CAP:
                return nets, boms, has_pdf
            low = name.lower()
            full = os.path.join(root, name)
            if low.endswith(".pdf"):
                has_pdf = True
            elif os.path.splitext(low)[1] in (inputs_tables.NETLIST_EXT + inputs_tables.CSV_EXT
                                              + inputs_tables.XLSX_EXT):
                kind = inputs_tables.classify_table_file(full)[0]
                if kind == "netlist":
                    nets.append(full)
                elif kind == "bom":
                    boms.append(full)
    return nets, boms, has_pdf


def scan_workspace(workspace):
    """Classify the immediate subfolders of the workspace root. Never recursive beyond
    counting files, and an SDK folder is never walked."""
    res = {"workspace": workspace, "sdk": [], "source": [], "docs": [], "other": [],
           "archives": []}
    try:
        names = sorted(os.listdir(workspace))
    except OSError:
        return res
    for name in names:
        full = os.path.join(workspace, name)
        if os.path.isfile(full):
            if ARCHIVE_RE.search(name) and "sdk" in name.lower():
                res["archives"].append(full)
            continue
        if not os.path.isdir(full) or name.startswith(".") or name in SCAN_SKIP_DIRS:
            continue
        form = sdk_form(full)
        if form:
            res["sdk"].append({"name": name, "path": full, "form": form})
            continue
        n_src, n_doc, docs, truncated = count_files(full)
        entry = {"name": name, "path": full, "n_source": n_src, "n_doc": n_doc,
                 "truncated": truncated}
        if n_src >= 1 and n_src >= n_doc:
            res["source"].append(entry)
        elif n_doc >= 1:
            role, why = docs_role(name, docs)
            entry["role"], entry["why"] = role, why
            res["docs"].append(entry)
        else:
            res["other"].append(entry)
    return res


def find_source_config(project):
    """(best, all): the structured hardware artifacts inside the source project, by the
    pattern order of SOURCE_CONFIG_PATTERNS, then the shortest path."""
    import fnmatch
    found = []
    base_depth = project.rstrip(os.sep).count(os.sep)
    for root, dirs, files in os.walk(project):
        depth = root.count(os.sep) - base_depth
        dirs[:] = sorted(d for d in dirs if d not in SCAN_SKIP_DIRS and not d.startswith("."))
        if depth >= SOURCE_CONFIG_DEPTH:
            dirs[:] = []
        for name in sorted(files):
            for rank, pat in enumerate(SOURCE_CONFIG_PATTERNS):
                if fnmatch.fnmatch(name.lower(), pat):
                    found.append((rank, len(os.path.join(root, name)), os.path.join(root, name)))
                    break
    found.sort()
    paths = [p for _r, _l, p in found]
    return (paths[0] if paths else None), paths


# --------------------------------------------------------------------------
# what the MCUXpresso server reported (saved by the agent)
# --------------------------------------------------------------------------
def load_detected(path):
    """The saved MCP results: {toolchains: [...], repositories: [...], providers: [...]}.
    Missing keys, wrong types and an unreadable file all give empty lists."""
    out = {"toolchains": [], "repositories": [], "providers": [], "present": False}
    if not path:
        return out
    data, err = read_json(path)
    if err or not isinstance(data, dict):
        return out
    out["present"] = True
    for key in ("toolchains", "repositories", "providers"):
        val = data.get(key)
        out[key] = [x for x in val if isinstance(x, dict)] if isinstance(val, list) else []
    return out


def gcc_name():
    return "arm-none-eabi-gcc.exe" if os.name == "nt" else "arm-none-eabi-gcc"


def map_toolchains(entries):
    """Arm GNU toolchains from listToolchains, newest first.
    Returns (usable, rejected): usable items {name, version, root, bin}; rejected {name, why}."""
    usable, rejected = [], []
    for e in entries:
        name = str(e.get("name") or "")
        root = str(e.get("toolchainPath") or "")
        if not TOOLCHAIN_NAME_RE.match(name):
            continue
        if not root:
            rejected.append({"name": name, "why": "no path"})
            continue
        bindir = os.path.join(root, "bin")
        if not os.path.isfile(os.path.join(bindir, gcc_name())):
            rejected.append({"name": name, "why": "no %s in %s" % (gcc_name(), bindir)})
            continue
        usable.append({"name": name, "version": str(e.get("version") or ""), "root": root,
                       "bin": bindir})
    usable.sort(key=lambda t: version_tuple(t["version"]), reverse=True)
    return usable, rejected


def map_repositories(entries):
    """MCUXpresso SDK entries of listRepositories (Zephyr and others are dropped)."""
    out = []
    seen = set()
    for e in entries:
        kind = str(e.get("type") or "")
        path = str(e.get("repoPath") or "")
        if not path or not kind.lower().startswith("mcuxpresso sdk"):
            continue
        if norm(path) in seen:
            continue
        seen.add(norm(path))
        out.append({"path": path, "version": str(e.get("version") or ""),
                    "name": os.path.basename(path.rstrip("/\\")), "exists": os.path.isdir(path)})
    return out


def map_segger(providers):
    """(path, installed): the SEGGER entry of listDebugProbes, or (None, False)."""
    for p in providers:
        if str(p.get("provider") or "").lower() == "segger":
            path = str(p.get("path") or "")
            installed = bool(p.get("installed"))
            if installed and path and os.path.isdir(path):
                return path, True
            return None, installed
    return None, False


def board_match(board, repos):
    """The repositories whose folder name contains the board name (letters and digits only)."""
    key = re.sub(r"[^a-z0-9]", "", str(board or "").lower())
    if not key:
        return []
    return [r for r in repos if key in re.sub(r"[^a-z0-9]", "", r["name"].lower())]


def repo_matches(a, b):
    """True when two paths name the same SDK: the outer folder and its inner mcuxsdk folder
    count as the same."""
    na, nb = norm(a), norm(b)
    if na == nb:
        return True
    return na == norm(os.path.join(b, "mcuxsdk")) or nb == norm(os.path.join(a, "mcuxsdk"))


def sdk_registered(sdk, repos_data):
    """The registered repository (dict) that matches the SDK path, or None."""
    for r in map_repositories(repos_data):
        if repo_matches(sdk, r["path"]):
            return r
    return None


def load_repos(path):
    """The repository entries from a saved listRepositories result (or the whole detect
    file). None when the file is missing or unreadable."""
    if not path:
        return None
    data, err = read_json(path)
    if err or data is None:
        return None
    if isinstance(data, list):
        return [x for x in data if isinstance(x, dict)]
    if isinstance(data, dict) and isinstance(data.get("repositories"), list):
        return [x for x in data["repositories"] if isinstance(x, dict)]
    return None


# --------------------------------------------------------------------------
# tools from PATH and the Config Tools lookup
# --------------------------------------------------------------------------
def true_case(path):
    """The file name as it is written on disk (shutil.which returns the PATHEXT case)."""
    folder, name = os.path.split(path)
    try:
        for entry in os.listdir(folder):
            if entry.lower() == name.lower():
                return os.path.join(folder, entry)
    except OSError:
        pass
    return path


def which_all(name, search_path=None):
    """Every match of a program name along PATH, in PATH order (not only the first)."""
    folders = (search_path if search_path is not None
               else os.environ.get("PATH", "")).split(os.pathsep)
    exts = [""]
    if os.name == "nt":
        exts = [e for e in os.environ.get("PATHEXT", ".EXE;.BAT;.CMD").split(";") if e]
        if os.path.splitext(name)[1]:
            exts = [""]
    found = []
    for folder in folders:
        if not folder:
            continue
        for ext in exts:
            cand = os.path.join(folder, name + ext)
            if os.path.isfile(cand) and os.access(cand, os.X_OK):
                cand = true_case(cand)
                if norm(cand) not in [norm(f) for f in found]:
                    found.append(cand)
    return found


def which(name, search_path=None):
    found = which_all(name, search_path)
    return found[0] if found else None


def real_python(search_path=None):
    """The first python on PATH that is not the Windows Store launcher stub."""
    for name in (("python", "python3") if os.name == "nt" else ("python3", "python")):
        for found in which_all(name, search_path):
            if not is_store_stub(found):
                return found
    return None


def config_tools_lookup():
    """(chosen_root, all_installs, note). Uses pin-clock-config/scripts/config_tools.py."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.join(os.path.dirname(os.path.dirname(here)), "pin-clock-config", "scripts")
    if os.path.isfile(os.path.join(scripts, "config_tools.py")):
        if scripts not in sys.path:
            sys.path.insert(0, scripts)
        try:
            import config_tools
            found = config_tools.find_config_tools()
            installs = config_tools.scan_installs()
        except Exception as exc:  # noqa: BLE001 - detection is best effort
            return None, [], "Config Tools lookup failed: %s" % exc
        root = found.get("root") if found.get("ok") else None
        return root, installs, ("" if root else found.get("error", ""))
    return None, [], "Config Tools lookup not available (pin-clock-config not found)"


# --------------------------------------------------------------------------
# draft
# --------------------------------------------------------------------------
def safe_name(text):
    name = re.sub(r"[^a-z0-9]+", "_", str(text).lower()).strip("_")
    return name or DEFAULT_DEMO


class Draft(object):
    def __init__(self):
        self.config = {}
        self.prov = {}
        self.questions = []
        self.alternatives = {}
        self.offers = []
        self.notes = []

    def put(self, dotted, value, provenance):
        keys = dotted.split(".")
        node = self.config
        for k in keys[:-1]:
            node = node.setdefault(k, {})
        node[keys[-1]] = value
        self.prov[dotted] = provenance

    def ask(self, field, text):
        self.questions.append({"field": field, "ask": text})

    def alt(self, field, items):
        self.alternatives[field] = items

    def as_dict(self):
        return {"config": self.config, "provenance": self.prov, "questions": self.questions,
                "alternatives": self.alternatives, "offers": self.offers, "notes": self.notes}


def build_draft(workspace, source_project=None, board=None, demo_name=None, detected=None,
                search_path=None, use_config_tools=True):
    """Build the draft for the workspace root. Reads only; never writes."""
    d = Draft()
    det = detected or load_detected(None)
    scan = scan_workspace(workspace)

    # --- source project ------------------------------------------------
    src = None
    if source_project:
        if os.path.isdir(source_project):
            src = os.path.abspath(source_project)
            d.put("inputs.source_project", fwd(src), "user: given by the user")
        else:
            d.notes.append("the source project path given does not exist: %s" % source_project)
    if src is None:
        cands = scan["source"]
        if len(cands) == 1:
            src = cands[0]["path"]
            d.put("inputs.source_project", fwd(src),
                  "detected: the only folder of the workspace with source files (%s)"
                  % cands[0]["name"])
        elif len(cands) > 1:
            d.alt("inputs.source_project", [fwd(c["path"]) for c in cands])
            d.ask("inputs.source_project", "Which folder is the project to port?")
        else:
            d.ask("inputs.source_project", "Where is the project to port? No folder of the "
                  "workspace root holds source files.")

    # --- demo name -------------------------------------------------------
    if demo_name:
        d.put("project.demo_name", demo_name, "user: given by the user")
    elif src:
        d.put("project.demo_name", safe_name(os.path.basename(src.rstrip("/\\"))),
              "derived: the source folder name, made safe for a file name")
    d.ask("project.target_is_evk", "Does the result target the EVK board itself (true) or a "
          "different custom board (false)? If false, also give inputs.target_board_config "
          "when the custom board has one.")

    # --- source config artifact -----------------------------------------
    if src:
        best, allp = find_source_config(src)
        if best:
            note = "detected: structured hardware artifact in the source project"
            if len(allp) > 1:
                note += " (1 of %d)" % len(allp)
                d.alt("inputs.source_config", [fwd(p) for p in allp[:10]])
            d.put("inputs.source_config", fwd(best), note)

    # --- documentation folders ------------------------------------------
    by_role = {}
    for entry in scan["docs"]:
        by_role.setdefault(entry["role"], []).append(entry)
    for role, field in (("source", "inputs.source_docs"), ("target", "inputs.target_docs")):
        items = by_role.get(role, [])
        if len(items) == 1:
            d.put(field, fwd(items[0]["path"]),
                  "detected: documentation folder; role suggested by %s (confirm)"
                  % (items[0]["why"] or "its content"))
        elif len(items) > 1:
            d.alt(field, [fwd(i["path"]) for i in items])
            d.ask(field, "Which of these folders holds the %s board documents?" % role)
    # --- netlists and BOMs inside the documentation folders ----------------
    for role in ("source", "target"):
        items = by_role.get(role, [])
        if len(items) != 1:
            continue
        nets, boms, has_pdf = find_tables(items[0]["path"])
        for kind, found in (("netlist", nets), ("bom", boms)):
            field = "inputs.%s_%s" % (role, kind)
            if len(found) == 1:
                d.put(field, fwd(found[0]),
                      "detected: the one %s in the %s documentation folder (by its content)"
                      % (kind, role))
            elif len(found) > 1:
                d.alt(field, [fwd(p) for p in found[:10]])
                d.ask(field, "Which file is the %s %s of the board?" % (role, kind))
        if has_pdf and not nets and not boms:
            d.notes.append("%s documents: only PDFs found, no BOM or netlist. Export both from "
                           "your CAD tool for reliable results; otherwise the run continues with "
                           "the PDF and marks what it reads as unreliable." % role)
    unknown = by_role.get("unknown", [])
    if unknown:
        d.alt("documentation.unassigned", [fwd(i["path"]) for i in unknown])
        d.ask("documentation.unassigned",
              "These document folders have no clear role. Say which are source board, target "
              "board or attached hardware documents.")
    hw_docs = by_role.get("hardware", [])
    if hw_docs:
        d.alt("additional_hardware.docs", [fwd(i["path"]) for i in hw_docs])
    d.ask("additional_hardware", "Is any shield, click board, breakout or display attached to "
          "the board? Give name, interface, connection and docs for each, or say none.")

    # --- EVK SDK ----------------------------------------------------------
    sdks = scan["sdk"]
    repos = map_repositories(det["repositories"])
    if len(sdks) == 1:
        d.put("inputs.evk_sdk", fwd(sdks[0]["path"]),
              "detected: the SDK folder of the workspace (%s)" % sdks[0]["form"])
    elif len(sdks) > 1:
        d.alt("inputs.evk_sdk", [fwd(s["path"]) for s in sdks])
        d.ask("inputs.evk_sdk", "Which SDK folder of the workspace is the EVK SDK?")
    elif scan["archives"]:
        d.alt("inputs.evk_sdk.archive", [fwd(a) for a in scan["archives"]])
        d.ask("inputs.evk_sdk", "No SDK folder in the workspace root, but an SDK archive is "
              "there. It can be extracted into the workspace root (sdk-check offers it).")
    elif repos:
        matches = board_match(board, repos)
        d.alt("inputs.evk_sdk", ["%s (%s)" % (fwd(r["path"]), r["version"]) for r in repos])
        if len(matches) == 1:
            d.put("inputs.evk_sdk", fwd(matches[0]["path"]),
                  "detected: the one registered MCUXpresso SDK whose folder name contains "
                  "the board name '%s'" % board)
        else:
            d.ask("inputs.evk_sdk", "No SDK folder in the workspace root. Pick one of the "
                  "SDKs registered with the MCUXpresso extension, or give another path.")
    else:
        d.ask("inputs.evk_sdk", "Where is the EVK SDK? Nothing found in the workspace root"
              + (" and the MCUXpresso server reported no SDK." if det["present"] else "."))

    # --- tools -------------------------------------------------------------
    usable, rejected = map_toolchains(det["toolchains"])
    gcc_root = None
    if usable:
        best = usable[0]
        d.put("tools.arm_gcc_bin", fwd(best["bin"]),
              "detected: MCUXpresso listToolchains (%s)" % best["version"])
        gcc_root = best["root"]
        if len(usable) > 1:
            d.alt("tools.arm_gcc_bin", [fwd(t["bin"]) for t in usable])
    else:
        found = which("arm-none-eabi-gcc", search_path)
        if found:
            d.put("tools.arm_gcc_bin", fwd(os.path.dirname(found)),
                  "detected: arm-none-eabi-gcc on PATH")
            gcc_root = os.path.dirname(os.path.dirname(found))
        else:
            d.ask("tools.arm_gcc_bin", "No Arm GNU toolchain was found.")
            d.offers.append({"tool": "mcuxpresso_installToolchain",
                             "args": {"name": "Arm GNU Toolchain"},
                             "why": "no usable Arm GNU toolchain was reported or found on PATH"})
    for r in rejected:
        d.notes.append("toolchain not used: %s (%s)" % (r["name"], r["why"]))
    if gcc_root:
        d.put("env.ARMGCC_DIR", fwd(gcc_root), "derived: the toolchain folder")

    cmake = which("cmake", search_path)
    if cmake:
        d.put("tools.cmake", fwd(cmake), "detected: cmake on PATH")
    ninja = which("ninja", search_path)
    if ninja:
        d.put("tools.ninja", fwd(ninja), "detected: ninja on PATH")
    else:
        make = which("make", search_path)
        if make:
            d.put("tools.make", fwd(make), "detected: make on PATH (no ninja found)")
    if not cmake:
        d.notes.append("cmake was not found on PATH")
    if not ninja and "tools.make" not in d.prov:
        d.notes.append("neither ninja nor make was found on PATH")
    py = real_python(search_path)
    if py:
        d.put("tools.python", fwd(py), "detected: python on PATH")
    else:
        d.put("tools.python", fwd(sys.executable),
              "derived: the interpreter that ran this script (no python on PATH)")

    seg_path, seg_installed = map_segger(det["providers"])
    if seg_path:
        d.put("tools.jlink", fwd(seg_path), "detected: MCUXpresso listDebugProbes (SEGGER)")
    elif det["present"] and det["providers"] and not seg_installed:
        d.offers.append({"tool": "mcuxpresso_installDependencies",
                         "args": {"dependencyType": "Debug Support"},
                         "why": "no SEGGER J-Link install was reported"})

    if use_config_tools:
        root, installs, note = config_tools_lookup()
        if root:
            d.put("tools.config_tools_path", fwd(root),
                  "detected: the Config Tools lookup (newest installed version)")
            d.put("env.MCUX_CONFIG_TOOLS_PATH", fwd(root), "derived: the Config Tools path")
            if len(installs) > 1:
                d.alt("tools.config_tools_path", [fwd(i["root"]) for i in installs])
        elif note:
            d.notes.append(note)

    # --- memory is off by default, written explicitly (decision D12) ---------
    d.put("memory.enabled", False, "default: memory is off; set it to true to use the "
          "shared lesson memory")
    d.notes.append("The MCUXpresso server %s." % (
        "was used (toolchains, repositories, probes)" if det["present"]
        else "was not used: no detect file was given"))
    return d


def order_config(cfg):
    """Key order of the written file: project, inputs, tools, memory, env, then the rest."""
    out = {}
    for key in ("project", "inputs", "tools", "memory", "index", "env", "guidelines",
                "additional_hardware"):
        if key in cfg:
            out[key] = cfg[key]
    for key in cfg:
        if key not in out:
            out[key] = cfg[key]
    return out


def cmd_draft(args):
    workspace = os.path.abspath(args.workspace or os.getcwd())
    if not os.path.isdir(workspace):
        say("ERROR: the workspace folder does not exist: %s" % workspace, err=True)
        return 2
    det = load_detected(args.detected)
    d = build_draft(workspace, args.source_project, args.board, args.demo_name, det)
    d.config = order_config(d.config)
    doc = d.as_dict()
    if not args.out:
        say(json.dumps(doc, indent=2))
        return 0
    os.makedirs(os.path.dirname(os.path.abspath(args.out)) or ".", exist_ok=True)
    with io.open(args.out, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(doc, indent=2) + "\n")
    say("DRAFT_FILE=%s" % args.out)
    say("DRAFT_WORKSPACE=%s" % fwd(workspace))
    say("DRAFT_FIELDS=%d" % len(d.prov))
    say("DRAFT_QUESTIONS=%d" % len(d.questions))
    for field in sorted(d.prov):
        node = d.config
        for k in field.split("."):
            node = node.get(k) if isinstance(node, dict) else None
        say("ROW|%s|%s|%s" % (field, clean(json.dumps(node) if not isinstance(node, str) else node),
                              clean(d.prov[field])))
    for q in d.questions:
        say("ASK|%s|%s" % (q["field"], clean(q["ask"])))
    for field in sorted(d.alternatives):
        say("ALT|%s|%s" % (field, clean("; ".join(d.alternatives[field]))))
    for o in d.offers:
        say("OFFER|%s|%s" % (o["tool"], clean(o["why"])))
    for n in d.notes:
        say("NOTE|%s" % clean(n))
    return 0


# --------------------------------------------------------------------------
# write
# --------------------------------------------------------------------------
def deep_merge(base, extra):
    """extra wins; objects are merged key by key, everything else is replaced."""
    if isinstance(base, dict) and isinstance(extra, dict):
        out = dict(base)
        for k, v in extra.items():
            out[k] = deep_merge(base[k], v) if k in base else v
        return out
    return extra


def apply_sets(cfg, sets):
    """--set KEY=VALUE with dotted keys; VALUE is JSON when it parses, else a string."""
    for item in sets or []:
        if "=" not in item:
            raise ValueError("--set needs KEY=VALUE, got '%s'" % item)
        key, _, raw = item.partition("=")
        try:
            val = json.loads(raw)
        except ValueError:
            val = raw
        node = cfg
        parts = key.strip().split(".")
        for p in parts[:-1]:
            nxt = node.get(p)
            if not isinstance(nxt, dict):
                nxt = {}
                node[p] = nxt
            node = nxt
        node[parts[-1]] = val
    return cfg


def validate_for_write(cfg, dest_dir):
    """The reasons a config may not be written (empty list when it may)."""
    reasons = []
    missing, bad, types = config_state(cfg)
    reasons.extend("missing required field %s" % m for m in missing)
    reasons.extend("path does not exist: %s" % b for b in bad)
    reasons.extend(types)
    errs = schema_errors(cfg)
    if errs:
        reasons.extend("schema: %s" % e for e in errs[:10])
    inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), dict) else {}
    protected = [inputs.get(k) for k in ("source_project", "source_docs", "target_docs", "evk_design",
                                         "source_netlist", "source_bom", "target_netlist",
                                         "target_bom")]
    hw = cfg.get("additional_hardware")
    if isinstance(hw, list):
        protected.extend(h.get("docs") for h in hw if isinstance(h, dict))
    for p in protected:
        if p and os.path.exists(str(p)) and is_inside(dest_dir, str(p)):
            reasons.append("the config would be written inside %s; the source project and the "
                           "documentation folders are never written to" % p)
    return reasons


def backup_path(path):
    cand = path + ".bak"
    n = 0
    while os.path.exists(cand):
        n += 1
        cand = "%s.bak.%d" % (path, n)
    return cand


def atomic_write(path, cfg):
    tmp = os.path.join(os.path.dirname(path), "." + os.path.basename(path) + ".tmp")
    with io.open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(json.dumps(cfg, indent=2) + "\n")
    os.replace(tmp, path)


def cmd_write(args):
    doc, err = read_json(args.draft)
    if err or not isinstance(doc, dict):
        say("ERROR: cannot read the draft: %s" % (err or "the root must be a JSON object"),
            err=True)
        return 2
    cfg = doc.get("config") if isinstance(doc.get("config"), dict) else doc
    try:
        cfg = apply_sets(json.loads(json.dumps(cfg)), args.set)
    except ValueError as exc:
        say("ERROR: %s" % exc, err=True)
        return 2
    dest_dir = os.path.abspath(args.dest)
    if not os.path.isdir(dest_dir):
        say("ERROR: the destination folder does not exist: %s" % dest_dir, err=True)
        return 2
    target = os.path.join(dest_dir, CONFIG_NAME)
    mode = "new"
    backup = None
    final = cfg
    if os.path.exists(target):
        if not args.update:
            say("CONFIG_EXISTS=%s" % target)
            say("ERROR: %s already exists; it is never overwritten. Use --update to merge the "
                "confirmed values into it (the old file is kept as .bak)." % target, err=True)
            return 1
        existing, rerr = read_json(target)
        if rerr or not isinstance(existing, dict):
            target = os.path.join(dest_dir, NEW_NAME)
            mode = "new_file_for_invalid"
            say("CONFIG_EXISTING_INVALID=1")
        else:
            final = deep_merge(existing, cfg)
            mode = "updated"
    final = order_config(final)
    reasons = validate_for_write(final, dest_dir)
    if reasons:
        for r in reasons:
            say("ERROR: %s" % r, err=True)
        say("CONFIG_WRITTEN=none")
        return 1
    if mode == "updated":
        backup = backup_path(target)
        shutil.copy2(target, backup)
    atomic_write(target, final)
    say("CONFIG_WRITTEN=%s" % target)
    say("CONFIG_MODE=%s" % mode)
    say("CONFIG_SHA256=%s" % sha256_file(target))
    say("CONFIG_BACKUP=%s" % (backup or "none"))
    errs = schema_errors(final)
    say("SCHEMA_ERRORS=%s" % ("skipped" if errs is None else len(errs)))
    return 0


# --------------------------------------------------------------------------
# sdk-check
# --------------------------------------------------------------------------
def sdk_repo_path(path):
    """The folder to hand to the MCUXpresso 'install local repository' tool."""
    if os.path.isdir(os.path.join(path, ".west")):
        return path
    parent = os.path.dirname(path.rstrip("/\\"))
    if os.path.basename(path.rstrip("/\\")) == "mcuxsdk" and os.path.isdir(
            os.path.join(parent, ".west")):
        return parent
    return path


def check_sdk(sdk, repos, workspace=None):
    """Pure core of sdk-check. repos is a list of listRepositories entries or None (no
    MCUXpresso server). Returns a dict with state, action and details."""
    res = {"sdk": sdk or "", "state": "missing", "action": "ask", "repo_path": "", "archive": "",
           "registered_as": "", "version": "", "mcp": "available" if repos is not None else "none"}
    exists = bool(sdk) and os.path.isdir(sdk)
    archives = []
    if workspace and os.path.isdir(workspace):
        archives = scan_workspace(workspace)["archives"]
    if repos is not None and sdk:
        reg = sdk_registered(sdk, repos)
        if reg:
            res.update(state="registered", action="none", registered_as=reg["path"],
                       version=reg["version"])
            return res
    if exists and not sdk_form(sdk) and not sdk_form(sdk_repo_path(sdk)):
        res.update(state="not_sdk", action="ask")
        return res
    if repos is None:
        if exists:
            res.update(state="local_unchecked", action="warn_no_mcp",
                       repo_path=sdk_repo_path(sdk))
        elif len(archives) == 1:
            res.update(state="archive", action="warn_no_mcp", archive=archives[0])
        else:
            res.update(state="missing", action="warn_no_mcp")
        return res
    if exists:
        res.update(state="local_unregistered", action="install_local_repo",
                   repo_path=sdk_repo_path(sdk))
    elif len(archives) == 1:
        res.update(state="archive", action="install_local_archive", archive=archives[0])
    elif len(archives) > 1:
        res.update(state="archive", action="ask")
    else:
        res.update(state="missing", action="offer_download")
    return res


def cmd_sdk_check(args):
    sdk = args.sdk
    workspace = args.workspace
    if args.config:
        cfg, err = read_json(args.config)
        if err or not isinstance(cfg, dict):
            say("ERROR: cannot read the config: %s" % (err or "the root must be an object"),
                err=True)
            return 2
        inputs = cfg.get("inputs") if isinstance(cfg.get("inputs"), dict) else {}
        sdk = sdk or inputs.get("evk_sdk")
        workspace = workspace or os.path.dirname(os.path.abspath(args.config))
    if not (sdk or args.config):
        say("ERROR: give --config or --sdk", err=True)
        return 2
    repos = load_repos(args.repos)
    res = check_sdk(sdk, repos, workspace)
    say("SDK_PATH=%s" % res["sdk"])
    say("SDK_MCP=%s" % res["mcp"])
    say("SDK_STATE=%s" % res["state"])
    say("SDK_ACTION=%s" % res["action"])
    if res["repo_path"]:
        say("SDK_REPO_PATH=%s" % res["repo_path"])
    if res["archive"]:
        say("SDK_ARCHIVE=%s" % res["archive"])
    if res["registered_as"]:
        say("SDK_REGISTERED_AS=%s" % res["registered_as"])
        say("SDK_VERSION=%s" % res["version"])
    return 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(prog="init_config.py")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("find")
    p.add_argument("--config")
    p.add_argument("--project")
    p.add_argument("--workspace")
    p.set_defaults(fn=cmd_find)

    p = sub.add_parser("draft")
    p.add_argument("--workspace")
    p.add_argument("--source-project")
    p.add_argument("--board")
    p.add_argument("--demo-name")
    p.add_argument("--detected")
    p.add_argument("--out")
    p.set_defaults(fn=cmd_draft)

    p = sub.add_parser("write")
    p.add_argument("--draft", required=True)
    p.add_argument("--dest", required=True)
    p.add_argument("--update", action="store_true")
    p.add_argument("--set", action="append")
    p.set_defaults(fn=cmd_write)

    p = sub.add_parser("sdk-check")
    p.add_argument("--config")
    p.add_argument("--sdk")
    p.add_argument("--repos")
    p.add_argument("--workspace")
    p.set_defaults(fn=cmd_sdk_check)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
