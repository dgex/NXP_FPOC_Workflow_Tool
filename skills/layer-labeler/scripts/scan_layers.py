#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - scan_layers.py (layer-labeler, Phase 3 helper)
# =============================================================================
# Purpose: give the Layer Labeling Pass a starting point, and measure how far
#          the reviewed map departed from it. The script never makes the final
#          decision: every label is the guess of a named rule, and the agent
#          reads the files and corrects the map.
#
# Two modes:
#
#   SCAN     scan_layers.py SOURCE_PROJECT [--json FILE] [--table] ...
#            Walks the project exactly like validate_artifact.py does (every
#            file except the version-control folders), so the draft covers the
#            same set of files that the Phase 3 gate expects. Each file gets
#            the first matching rule: the user's --rules file, the vendor packs
#            that apply to the project (for example "st"), then the "generic"
#            pack. The rules are data (references/scan_rules.json). A folder
#            that is not source (IDE metadata, a Python virtual environment,
#            node_modules, a build tree) becomes ONE directory entry
#            ("path/", action drop). A file that no rule matches is marked
#            ambiguous; a rule may also mark its files ambiguous.
#            The JSON is a DRAFT: generated_by starts with "scan_layers.py",
#            and validate_artifact.py rejects such a map (LAYER_MAP_UNREVIEWED)
#            until the reviewer replaces that field. The script refuses to
#            write a file named layer_map.json, so it can never overwrite the
#            reviewed map.
#
#   COMPARE  scan_layers.py --compare DRAFT.json FINAL.json [--report FILE]
#            Records how the final map differs from the draft: per draft entry
#            the final layer and action, the draft paths the final map no
#            longer lists, the final entries that match no draft path, and a
#            tally of the rules whose labels were overridden. Writes
#            layer_map_diff.md. Neither map is changed.
#
# Output is deterministic: sorted walk, sort key (layer in taxonomy order,
# lower-case path), no timestamps, ASCII JSON with LF line ends.
#
# Stdout (KEY=VALUE, then findings):
#   SCAN: SCAN_SOURCE, SCAN_PACKS, SCAN_FILES_ON_DISK, SCAN_ENTRIES,
#         SCAN_DIR_ENTRIES, SCAN_AMBIGUOUS, SCAN_UNMATCHED, SCAN_SUMMARY,
#         SCAN_JSON, SCAN_NEXT, RESULT=draft_written
#   COMPARE: COMPARE_DRAFT, COMPARE_FINAL, DRAFT_ENTRIES, FINAL_ENTRIES, SAME,
#         CHANGED_LAYER, CHANGED_ACTION, REFINED, NOT_LISTED, NEW_IN_FINAL,
#         AMBIGUOUS_DRAFT, AMBIGUOUS_FINAL, RULES_OVERRIDDEN, REPORT,
#         RESULT=compared
#   ERROR[CODE]: text      WARN[CODE]: text
#
# Error codes: RULES_MISSING, RULES_UNREADABLE, RULES_INVALID, NO_FILES,
#   DRAFT_NAME_REFUSED, NOT_A_DIRECTORY, PACK_UNKNOWN, WRITE_FAILED,
#   COMPARE_UNREADABLE.
#
# Exit codes: 0 ok, 1 error, 2 usage, 3 rules file missing or invalid.
#
# Standalone: this skill imports nothing from board-migrator. VCS_SKIP below
# must equal the one in board-migrator/scripts/validate_artifact.py (a test
# checks it).
# Standard library only. Python 3.8+.
# =============================================================================

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_RULES = os.path.join(HERE, "..", "references", "scan_rules.json")

LAYERS = ("APPLICATION", "HAL/DRIVER", "BSP/BOARD", "PORT-GLUE", "BUILD/CONFIG", "THIRD-PARTY")
ACTIONS = ("preserve", "replace", "author", "adapt", "drop")
VCS_SKIP = (".git", ".svn", ".hg", ".boardmig", "__pycache__")
GENERATED_BY = "scan_layers.py (draft, not reviewed)"
REFUSED_NAME = "layer_map.json"
UNMATCHED_ID = "none"
UNMATCHED_WHY = "no rule matched; read the file to find its layer"
MAX_LISTED = 300

TOP_KEYS = ("schema_version", "packs")
PACK_KEYS = ("name", "description", "detect", "rules", "dir_rules")
RULE_KEYS = ("id", "match", "ext", "layer", "action", "ambiguous", "why")
DIR_RULE_KEYS = ("id", "match", "top_contains", "contains", "not_contains", "layer", "action", "why")


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
class Findings(object):
    def __init__(self):
        self.items = []

    def add(self, level, code, msg):
        self.items.append((level, code, msg))

    def count(self, level):
        return len([1 for lv, _c, _m in self.items if lv == level])


def ascii_text(s):
    return str(s).encode("ascii", "replace").decode("ascii")


def norm(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def glob_regex(pat):
    """Glob to regex. '**/' is any number of folders (also none), '**' is anything, '*' stays
    inside one path segment. Case-insensitive."""
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i + 3] == "**/":
                out.append("(?:.*/)?")
                i += 3
                continue
            if pat[i:i + 2] == "**":
                out.append(".*")
                i += 2
                continue
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        elif c in ".^$+{}()[]|\\":
            out.append("\\" + c)
        else:
            out.append(c)
        i += 1
    return re.compile("^" + "".join(out) + "$", re.IGNORECASE)


def compile_patterns(pats):
    """[(applies to the whole path?, regex)]. A pattern with a slash is matched against the
    relative path, any other against the file or folder name."""
    return [("/" in p, glob_regex(p)) for p in pats]


def any_match(compiled, rel, base):
    for whole, rx in compiled:
        if rx.match(rel if whole else base):
            return True
    return False


def str_list(v):
    if isinstance(v, str) and v.strip():
        return [v.strip()]
    if isinstance(v, list) and v and all(isinstance(x, str) and x.strip() for x in v):
        return [x.strip() for x in v]
    return None


# ----------------------------------------------------------------------------
# the rules file
# ----------------------------------------------------------------------------
def check_rule(r, where, dir_rule, ids, errs):
    if not isinstance(r, dict):
        errs.append("%s: a rule must be an object" % where)
        return None
    allowed = DIR_RULE_KEYS if dir_rule else RULE_KEYS
    rid = r.get("id")
    if not isinstance(rid, str) or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", rid):
        errs.append("%s: 'id' must be a short name made of letters, digits, '_', '.' or '-'" % where)
        rid = "?"
    elif rid == UNMATCHED_ID:
        errs.append("%s: the id '%s' is reserved for files no rule matched" % (where, UNMATCHED_ID))
    elif rid in ids:
        errs.append("%s: the id '%s' is used twice" % (where, rid))
    else:
        ids.add(rid)
    where = "%s (%s)" % (where, rid)
    for k in r:
        if k not in allowed:
            errs.append("%s: unknown key '%s' (allowed: %s)" % (where, k, ", ".join(allowed)))
    match = str_list(r.get("match"))
    if match is None:
        errs.append("%s: 'match' must be a pattern or a non-empty list of patterns" % where)
    if r.get("layer") not in LAYERS:
        errs.append("%s: 'layer' must be one of %s" % (where, ", ".join(LAYERS)))
    if r.get("action") not in ACTIONS:
        errs.append("%s: 'action' must be one of %s" % (where, ", ".join(ACTIONS)))
    if not isinstance(r.get("why"), str) or not r.get("why").strip():
        errs.append("%s: 'why' is required (one line of ASCII text)" % where)
    elif any(ord(c) > 127 for c in r["why"]):
        errs.append("%s: 'why' must be ASCII" % where)
    if "ambiguous" in r and not isinstance(r["ambiguous"], bool):
        errs.append("%s: 'ambiguous' must be true or false" % where)
    ext = None
    if not dir_rule and "ext" in r:
        ext = str_list(r["ext"])
        if ext is None or not all(e.startswith(".") for e in ext):
            errs.append("%s: 'ext' must be a list of extensions that start with '.'" % where)
            ext = None
    extra = {}
    if dir_rule:
        for k in ("top_contains", "contains", "not_contains"):
            if k in r:
                v = str_list(r[k])
                if v is None:
                    errs.append("%s: '%s' must be a pattern or a non-empty list of patterns" % (where, k))
                extra[k] = v or []
    if match is None:
        return None
    out = dict(r)
    out["_match"] = compile_patterns([m.lower() for m in match])
    if ext:
        out["_ext"] = [e.lower() for e in ext]
    if dir_rule:
        out["_top"] = [x.lower() for x in extra.get("top_contains", [])]
        out["_contains"] = compile_patterns([x.lower() for x in extra.get("contains", [])])
        out["_not_contains"] = compile_patterns([x.lower() for x in extra.get("not_contains", [])])
    return out


def load_rules(path, label):
    """Return (packs, errors). Never skips a problem: a rules file with errors is not used."""
    errs = []
    try:
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (IOError, OSError) as e:
        return [], [("RULES_UNREADABLE", "cannot read the %s rules file %s: %s" % (label, path, e))]
    except ValueError as e:
        return [], [("RULES_INVALID", "the %s rules file %s is not valid JSON: %s" % (label, path, e))]
    if not isinstance(data, dict):
        return [], [("RULES_INVALID", "the %s rules file %s must hold a JSON object" % (label, path))]
    for k in data:
        if k not in TOP_KEYS:
            errs.append("%s: unknown top-level key '%s'" % (label, k))
    if data.get("schema_version") != "1.0":
        errs.append("%s: schema_version must be \"1.0\"" % label)
    packs_in = data.get("packs")
    if not isinstance(packs_in, list) or not packs_in:
        errs.append("%s: 'packs' must be a non-empty list" % label)
        packs_in = []
    packs, names, ids = [], set(), set()
    for pi, p in enumerate(packs_in):
        where = "%s pack %d" % (label, pi + 1)
        if not isinstance(p, dict):
            errs.append("%s: a pack must be an object" % where)
            continue
        for k in p:
            if k not in PACK_KEYS:
                errs.append("%s: unknown key '%s'" % (where, k))
        name = p.get("name")
        if not isinstance(name, str) or not re.match(r"^[a-z0-9][a-z0-9_-]*$", name):
            errs.append("%s: 'name' must be lower-case letters, digits, '_' or '-'" % where)
            continue
        if name in names:
            errs.append("%s: the pack name '%s' is used twice" % (where, name))
        names.add(name)
        where = "%s pack '%s'" % (label, name)
        detect = None
        if "detect" in p:
            detect = str_list(p["detect"])
            if detect is None:
                errs.append("%s: 'detect' must be a pattern or a non-empty list of patterns" % where)
        rules, dir_rules = [], []
        for ri, r in enumerate(p.get("rules") or []):
            cr = check_rule(r, "%s rule %d" % (where, ri + 1), False, ids, errs)
            if cr is not None:
                rules.append(cr)
        for ri, r in enumerate(p.get("dir_rules") or []):
            cr = check_rule(r, "%s dir_rule %d" % (where, ri + 1), True, ids, errs)
            if cr is not None:
                dir_rules.append(cr)
        if not rules and not dir_rules:
            errs.append("%s: the pack has no rules" % where)
        packs.append({"name": name, "detect": compile_patterns([d.lower() for d in detect]) if detect else None,
                      "has_detect": detect is not None, "rules": rules, "dir_rules": dir_rules})
    if errs:
        return [], [("RULES_INVALID", e) for e in errs]
    return packs, []


# ----------------------------------------------------------------------------
# the walk and the classification
# ----------------------------------------------------------------------------
def walk_files(root):
    """Every file except the version-control folders, like validate_artifact.py."""
    res = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in VCS_SKIP)
        for fn in sorted(files):
            res.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    return res


def select_packs(user_packs, shipped, files, forced, no_vendor):
    """User packs first, then the vendor packs that apply, then the generic pack."""
    def detected(p):
        for rel in files:
            low = rel.lower()
            if any_match(p["detect"], low, low.rsplit("/", 1)[-1]):
                return True
        return False

    chosen = []
    for p in user_packs:
        if not p["has_detect"] or p["name"] in forced or detected(p):
            chosen.append(p)
    generic = None
    for p in shipped:
        if p["name"] == "generic":
            generic = p
            continue
        if p["name"] in forced:
            chosen.append(p)
        elif not no_vendor and p["has_detect"] and detected(p):
            chosen.append(p)
        elif not p["has_detect"] and not no_vendor:
            chosen.append(p)
    if generic is not None:
        chosen.append(generic)
    return chosen


def folder_entries(files, packs):
    """Folders that are not source. Returns (entries, dropped prefixes). A folder is judged by the
    first dir rule it satisfies; one entry replaces everything below it."""
    dir_rules = []
    for p in packs:
        dir_rules.extend(p["dir_rules"])
    if not dir_rules:
        return [], []
    parent_files = {}
    folders = set()
    for rel in files:
        parts = rel.split("/")
        for i in range(1, len(parts)):
            folders.add("/".join(parts[:i]))
        parent = "/".join(parts[:-1])
        parent_files.setdefault(parent, []).append(parts[-1].lower())
    entries, dropped = [], []
    for d in sorted(folders, key=lambda x: (x.count("/"), x.lower())):
        low = d.lower()
        if any(low.startswith(x) for x in dropped):
            continue
        name = low.rsplit("/", 1)[-1]
        beneath = None
        for r in dir_rules:
            if not any_match(r["_match"], name, name):
                continue
            top = parent_files.get(d, [])
            if r["_top"] and not any(t in top for t in r["_top"]):
                continue
            if r["_contains"] or r["_not_contains"]:
                if beneath is None:
                    prefix = low + "/"
                    beneath = [f.lower() for f in files if f.lower().startswith(prefix)]
                base = [b.rsplit("/", 1)[-1] for b in beneath]
                if r["_contains"] and not any(any_match(r["_contains"], b, b) for b in base):
                    continue
                if r["_not_contains"] and any(any_match(r["_not_contains"], b, b) for b in base):
                    continue
            if beneath is None:
                prefix = low + "/"
                if not any(f.lower().startswith(prefix) for f in files):
                    continue
            entries.append({
                "path": d + "/", "layer": r["layer"], "action": r["action"],
                "rationale": "rule %s: %s" % (r["id"], r["why"]), "ambiguous": False})
            dropped.append(low + "/")
            break
    return entries, dropped


def classify(rel, packs):
    low = rel.lower()
    base = low.rsplit("/", 1)[-1]
    ext = os.path.splitext(base)[1]
    for p in packs:
        for r in p["rules"]:
            if "_ext" in r and ext not in r["_ext"]:
                continue
            if any_match(r["_match"], low, base):
                return {"path": rel, "layer": r["layer"], "action": r["action"],
                        "rationale": "rule %s: %s" % (r["id"], r["why"]),
                        "ambiguous": r.get("ambiguous") is True}
    return {"path": rel, "layer": "APPLICATION", "action": "preserve",
            "rationale": "rule %s: %s" % (UNMATCHED_ID, UNMATCHED_WHY), "ambiguous": True}


def sort_key(e):
    return (LAYERS.index(e["layer"]), e["path"].lower())


def build_draft(root, files, packs, demo_name):
    dir_entries, dropped = folder_entries(files, packs)
    entries = list(dir_entries)
    for rel in files:
        low = rel.lower()
        if any(low.startswith(x) for x in dropped):
            continue
        entries.append(classify(rel, packs))
    entries.sort(key=sort_key)
    counts = {}
    for e in entries:
        counts[e["layer"]] = counts.get(e["layer"], 0) + 1
    amb = len([e for e in entries if e["ambiguous"]])
    unmatched = len([e for e in entries if e["rationale"].startswith("rule %s:" % UNMATCHED_ID)])
    warnings = [
        "Unreviewed draft written by scan_layers.py: every label is the guess of the rule named in its "
        "rationale. Read the files, correct the map, then replace generated_by before saving it as "
        "layer_map.json.",
        "Rule packs used: %s." % ", ".join(p["name"] for p in packs),
    ]
    if unmatched:
        warnings.append("%d file(s) matched no rule and are marked ambiguous." % unmatched)
    if amb:
        warnings.append("%d entries are marked ambiguous: read each one before deciding its layer." % amb)
    doc = {
        "demo_name": demo_name,
        "source_project": root.replace("\\", "/"),
        "generated_by": GENERATED_BY,
        "requires_user_approval": amb > 0,
        "warnings": warnings,
        "summary": dict((k, counts[k]) for k in sorted(counts)),
        "files": entries,
    }
    return doc, len(dir_entries), amb, unmatched


def write_text(path, text):
    folder = os.path.dirname(os.path.abspath(path))
    os.makedirs(folder, exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    os.replace(tmp, path)


def print_table(entries):
    print("%-13s %-9s %-4s %s" % ("LAYER", "ACTION", "AMB", "PATH  (rule)"))
    print("-" * 78)
    for e in entries:
        rid = re.match(r"^rule ([^:]*):", e["rationale"])
        print("%-13s %-9s %-4s %s  (%s)" % (e["layer"], e["action"], "?" if e["ambiguous"] else "",
                                            ascii_text(e["path"]), rid.group(1) if rid else ""))
    print("-" * 78)


# ----------------------------------------------------------------------------
# compare
# ----------------------------------------------------------------------------
def parse_specs(entries):
    """Final map paths as match specs: exact, folder ('x/') or glob; the producer's grouped
    'a/ , b/' form is split."""
    exact, dirs, globs = {}, [], []
    for e in entries:
        raw = e.get("path")
        if not isinstance(raw, str) or not raw.strip():
            continue
        parts = [p.strip() for p in raw.split(",") if p.strip()] if "," in raw else [raw]
        for p in parts:
            k = norm(p).lower()
            if "*" in k or "?" in k:
                globs.append({"key": k, "rx": glob_regex(k), "entry": e})
            elif k.endswith("/"):
                dirs.append({"key": k, "entry": e})
            else:
                exact.setdefault(k, {"key": k, "entry": e})
    return exact, dirs, globs


def find_cover(low, specs):
    exact, dirs, globs = specs
    if low in exact:
        return exact[low]
    best = None
    for s in dirs:
        if low.startswith(s["key"]) and (best is None or len(s["key"]) > len(best["key"])):
            best = s
    if best is not None:
        return best
    for s in globs:
        if s["rx"].match(low):
            return s
    return None


def rule_of(entry):
    m = re.match(r"^rule ([A-Za-z0-9_.-]+):", str(entry.get("rationale", "")))
    return m.group(1) if m else UNMATCHED_ID


def load_map(path):
    with open(path, "r", encoding="utf-8") as f:
        data = json.load(f)
    if not isinstance(data, dict) or not isinstance(data.get("files"), list):
        raise ValueError("no 'files' list")
    return data, [e for e in data["files"] if isinstance(e, dict) and isinstance(e.get("path"), str)]


def compare_maps(draft_entries, final_entries):
    specs = parse_specs(final_entries)
    all_keys = [k for s in (list(specs[0].values()) + specs[1] + specs[2]) for k in [s["key"]]]
    res = {"same": [], "layer": [], "action": [], "refined": [], "missing": [], "new": []}
    tally = {}
    amb_final = len([e for e in final_entries if e.get("ambiguous") is True])
    for d in sorted(draft_entries, key=lambda e: e["path"].lower()):
        low = norm(d["path"]).lower()
        rid = rule_of(d)
        t = tally.setdefault(rid, {"used": 0, "kept": 0, "overridden": 0})
        cover = find_cover(low, specs)
        if cover is None:
            if low.endswith("/") and any(k.startswith(low) for k in all_keys):
                res["refined"].append(d)
            else:
                res["missing"].append(d)
            continue
        f = cover["entry"]
        t["used"] += 1
        if f.get("layer") != d.get("layer"):
            res["layer"].append((d, f))
            t["overridden"] += 1
        elif f.get("action") != d.get("action"):
            res["action"].append((d, f))
            t["overridden"] += 1
        else:
            res["same"].append((d, f))
            t["kept"] += 1
    draft_paths = set(norm(d["path"]).lower() for d in draft_entries)
    draft_dirs = [p for p in draft_paths if p.endswith("/")]
    listed = set()
    for s in list(specs[0].values()) + specs[1] + specs[2]:
        k = s["key"]
        if k.split("/")[0] in VCS_SKIP:
            continue  # version-control folders are never walked, naming them is fine
        if "rx" in s:
            hit = any(s["rx"].match(p) for p in draft_paths)
        else:
            hit = (k in draft_paths or any(p.startswith(k) for p in draft_paths)
                   or any(k.startswith(p) for p in draft_dirs))
        if not hit and id(s["entry"]) not in listed:
            listed.add(id(s["entry"]))
            res["new"].append(s["entry"])
    return res, tally, amb_final


def render_diff(draft_path, final_path, res, tally, n_draft, n_final, amb_draft, amb_final):
    L = []
    L.append("# Layer map diff: scan draft against the final map")
    L.append("")
    L.append("Draft: %s" % ascii_text(os.path.basename(draft_path)))
    L.append("Final: %s" % ascii_text(os.path.basename(final_path)))
    L.append("")
    L.append("This report only records the difference. Neither map was changed. The rule tally says which")
    L.append("rules of scan_rules.json were overridden by the reviewer, so that they can be improved.")
    L.append("")
    L.append("| item | count |")
    L.append("|---|---|")
    rows = [("draft entries", n_draft), ("final entries", n_final),
            ("same layer and action", len(res["same"])), ("layer changed", len(res["layer"])),
            ("only the action changed", len(res["action"])),
            ("folder entry split into finer entries", len(res["refined"])),
            ("draft paths not listed in the final map", len(res["missing"])),
            ("final entries that match no draft path", len(res["new"])),
            ("ambiguous in the draft", amb_draft), ("ambiguous in the final map", amb_final)]
    for k, v in rows:
        L.append("| %s | %d |" % (k, v))

    def listing(title, items, fmt):
        L.append("")
        L.append("## %s (%d)" % (title, len(items)))
        if not items:
            L.append("")
            L.append("None.")
            return
        L.append("")
        for it in items[:MAX_LISTED]:
            L.append(fmt(it))
        if len(items) > MAX_LISTED:
            L.append("- ... and %d more" % (len(items) - MAX_LISTED))

    def changed(pair):
        d, f = pair
        return "- %s: draft %s / %s (rule %s), final %s / %s" % (
            ascii_text(d["path"]), d["layer"], d["action"], rule_of(d), f.get("layer"), f.get("action"))

    listing("Layer changed", res["layer"], changed)
    listing("Only the action changed", res["action"], changed)
    listing("Draft paths not listed in the final map", res["missing"],
            lambda d: "- %s (rule %s)" % (ascii_text(d["path"]), rule_of(d)))
    listing("Final entries that match no draft path", res["new"],
            lambda e: "- %s" % ascii_text(e.get("path")))
    L.append("")
    L.append("## Rule tally")
    L.append("")
    L.append("| rule | used | kept | overridden |")
    L.append("|---|---|---|---|")
    for rid in sorted(tally, key=lambda r: (-tally[r]["overridden"], r)):
        t = tally[rid]
        if t["used"]:
            L.append("| %s | %d | %d | %d |" % (rid, t["used"], t["kept"], t["overridden"]))
    return "\n".join(L) + "\n"


def run_compare(args, find):
    draft_path, final_path = os.path.abspath(args.compare[0]), os.path.abspath(args.compare[1])
    try:
        _dd, draft = load_map(draft_path)
        _fd, final = load_map(final_path)
    except (IOError, OSError, ValueError) as e:
        find.add("ERROR", "COMPARE_UNREADABLE", "cannot read a layer map: %s" % e)
        return 1, []
    res, tally, amb_final = compare_maps(draft, final)
    amb_draft = len([e for e in draft if e.get("ambiguous") is True])
    report = os.path.abspath(args.report or os.path.join(os.path.dirname(final_path), "layer_map_diff.md"))
    try:
        write_text(report, render_diff(draft_path, final_path, res, tally, len(draft), len(final),
                                       amb_draft, amb_final))
    except (IOError, OSError) as e:
        find.add("ERROR", "WRITE_FAILED", "cannot write %s: %s" % (report, e))
        return 1, []
    over = len([r for r in tally if tally[r]["overridden"]])
    keys = [("COMPARE_DRAFT", draft_path.replace("\\", "/")), ("COMPARE_FINAL", final_path.replace("\\", "/")),
            ("DRAFT_ENTRIES", len(draft)), ("FINAL_ENTRIES", len(final)),
            ("SAME", len(res["same"])), ("CHANGED_LAYER", len(res["layer"])),
            ("CHANGED_ACTION", len(res["action"])), ("REFINED", len(res["refined"])),
            ("NOT_LISTED", len(res["missing"])), ("NEW_IN_FINAL", len(res["new"])),
            ("AMBIGUOUS_DRAFT", amb_draft), ("AMBIGUOUS_FINAL", amb_final),
            ("RULES_OVERRIDDEN", over), ("REPORT", report.replace("\\", "/"))]
    return 0, keys


# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------
def emit(find, keys):
    for k, v in keys:
        print("%s=%s" % (k, ascii_text(v)))
    for lv, cd, msg in find.items:
        print("%s[%s]: %s" % (lv, cd, ascii_text(msg)))


def build_parser():
    ap = argparse.ArgumentParser(
        description="Draft layer labels for a source project, or compare a draft with the final map.")
    ap.add_argument("source_project", nargs="?", help="path to the source project root")
    ap.add_argument("--json", dest="json_out", help="write the draft layer map here (not layer_map.json)")
    ap.add_argument("--table", action="store_true", help="also print every entry")
    ap.add_argument("--rules", help="extra rules file (same format as references/scan_rules.json); its "
                    "packs are used before the shipped ones")
    ap.add_argument("--pack", action="append", default=[], help="use this vendor pack even if it was "
                    "not detected (repeatable)")
    ap.add_argument("--no-vendor", action="store_true", help="do not detect vendor packs; only the "
                    "generic pack, the --rules file and --pack names are used")
    ap.add_argument("--demo-name", default="", help="demo_name for the draft map")
    ap.add_argument("--all", action="store_true", help="accepted and ignored: every file is always listed")
    ap.add_argument("--compare", nargs=2, metavar=("DRAFT", "FINAL"), help="compare a draft with the "
                    "final map and write layer_map_diff.md")
    ap.add_argument("--report", help="report file for --compare (default: layer_map_diff.md next to FINAL)")
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    find = Findings()

    if args.compare:
        code, keys = run_compare(args, find)
        if code:
            emit(find, [])
            print("RESULT=fail")
            return code
        emit(find, keys)
        print("RESULT=compared")
        return 0

    if not args.source_project:
        ap.error("give the source project folder, or --compare DRAFT FINAL")
    root = os.path.abspath(args.source_project)
    if not os.path.isdir(root):
        find.add("ERROR", "NOT_A_DIRECTORY", "not a directory: %s" % root)
        emit(find, [])
        print("RESULT=fail")
        return 2
    if args.json_out and os.path.basename(args.json_out).lower() == REFUSED_NAME:
        find.add("ERROR", "DRAFT_NAME_REFUSED", "the draft must not be named %s: that name is the reviewed "
                 "map and a draft must never overwrite it (suggestion: layer_map.draft.json)" % REFUSED_NAME)
        emit(find, [])
        print("RESULT=fail")
        return 2

    shipped, errs = load_rules(os.path.abspath(DEFAULT_RULES), "shipped")
    if errs and errs[0][0] == "RULES_UNREADABLE":
        errs = [("RULES_MISSING", errs[0][1])]
    user = []
    if not errs and args.rules:
        user, errs = load_rules(os.path.abspath(args.rules), "user")
    if not errs:
        names = set(p["name"] for p in shipped)
        clash = [p["name"] for p in user if p["name"] in names]
        for n in clash:
            errs.append(("RULES_INVALID", "the user pack '%s' has the name of a shipped pack" % n))
        known = names | set(p["name"] for p in user)
        for n in args.pack:
            if n not in known:
                find.add("ERROR", "PACK_UNKNOWN", "no pack named '%s' (known: %s)" % (n, ", ".join(sorted(known))))
        user_ids = set(r["id"] for p in user for r in p["rules"] + p["dir_rules"])
        for p in shipped:
            for r in p["rules"] + p["dir_rules"]:
                if r["id"] in user_ids:
                    errs.append(("RULES_INVALID", "the rule id '%s' is used by the shipped and the user rules"
                                 % r["id"]))
    if errs:
        for code, msg in errs:
            find.add("ERROR", code, msg)
        emit(find, [])
        print("RESULT=fail")
        return 3
    if find.count("ERROR"):
        emit(find, [])
        print("RESULT=fail")
        return 2

    files = walk_files(root)
    if not files:
        find.add("ERROR", "NO_FILES", "no file found under %s" % root)
        emit(find, [])
        print("RESULT=fail")
        return 1
    packs = select_packs(user, shipped, files, set(args.pack), args.no_vendor)
    doc, n_dirs, amb, unmatched = build_draft(root, files, packs, args.demo_name)
    keys = [("SCAN_SOURCE", root.replace("\\", "/")),
            ("SCAN_PACKS", ",".join(p["name"] for p in packs)),
            ("SCAN_FILES_ON_DISK", len(files)), ("SCAN_ENTRIES", len(doc["files"])),
            ("SCAN_DIR_ENTRIES", n_dirs), ("SCAN_AMBIGUOUS", amb), ("SCAN_UNMATCHED", unmatched),
            ("SCAN_SUMMARY", ",".join("%s=%d" % (k, v) for k, v in doc["summary"].items()))]
    if args.table:
        print_table(doc["files"])
    if args.json_out:
        try:
            write_text(args.json_out, json.dumps(doc, indent=2, ensure_ascii=True) + "\n")
        except (IOError, OSError) as e:
            find.add("ERROR", "WRITE_FAILED", "cannot write %s: %s" % (args.json_out, e))
            emit(find, keys)
            print("RESULT=fail")
            return 1
        keys.append(("SCAN_JSON", os.path.abspath(args.json_out).replace("\\", "/")))
        keys.append(("SCAN_NEXT", "review every entry (start with the ambiguous ones), write the final "
                     "layer_map.json with your own generated_by, then run scan_layers.py --compare"))
    else:
        keys.append(("SCAN_NEXT", "run again with --json layer_map.draft.json to keep the draft"))
    emit(find, keys)
    print("RESULT=draft_written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
