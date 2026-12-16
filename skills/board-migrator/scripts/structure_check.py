#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - keep the structure of the source project (CRITICAL RULE 21)
# =============================================================================
#
# Purpose: The migrated project keeps the layout of the source project as far as
#          the target allows. The manifest carries a `path_map` that says, for
#          every source file, what happened to it:
#              kept      same relative path in the new project
#              moved     a new path (target) and a reason
#              replaced  new file(s) (target) and a reason
#              dropped   not carried, with a reason
#          Files the layer map drops need no entry (they count as dropped).
#          An entry names a file, a folder ("Core/Src/") or a glob ("Core/*.h");
#          the most specific entry wins, so a folder can be `replaced` as a whole
#          and one file in it still be `kept`.
#
#          plan       Check the map against the source tree and the layer map and
#                     write ./output/structure_map.md (the before/after tree and the
#                     retention summary shown at the Phase 4 plan gate).
#          delivered  Do the plan check, then compare the map with the delivered
#                     project: a kept or moved file that is missing, a kept file that
#                     now lives somewhere else without an entry, a missing replacement.
#
#          journal.py (guards >= 6) runs the same check inside `phase.end 4` (plan)
#          and `phase.end 7.5` (delivered). Each command also writes a
#          script-only `structure.check` event when a journal exists.
#
# Trust model: like journal.py this is an audit and guard aid, not a security
#          boundary. It reads the source tree and the project; it writes only
#          structure_map.md (plan mode) and the journal event.
#
# Standard library only. Python 3.8+.
#
# Usage:
#   python structure_check.py plan      [--out DIR] [--source DIR] [--no-write] [--depth N]
#   python structure_check.py delivered [--out DIR] [--source DIR] [--project DIR]
#
# Exit codes: 0 pass (or skipped: no source project) | 1 errors found | 2 usage
# =============================================================================

import argparse
import hashlib
import io
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
SOURCE_SKIP_DIRS = (".git", ".svn", ".hg", "__pycache__", ".boardmig")
PROJECT_SKIP_DIRS = (".git", ".svn", ".hg", "__pycache__", ".boardmig", "__repo__")
BUILD_MARKERS = ("CMakeCache.txt", "build.ninja")
REPARSE_POINT = 0x400  # Windows junctions and symbolic links
STATUSES = ("kept", "moved", "replaced", "dropped")
NEEDS_REASON = ("moved", "replaced", "dropped")
MAP_FILE = "structure_map.md"
MAX_PER_CODE = 15
LAYER_EXPECT = {
    # layer-map action -> path_map statuses that agree with it
    "preserve": ("kept", "moved"),
    "drop": ("dropped",),
    "replace": ("replaced", "dropped"),
    "author": ("replaced", "dropped"),
}


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def norm_rel(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def is_glob(p):
    return "*" in p or "?" in p


def glob_regex(pat):
    out, i = [], 0
    while i < len(pat):
        c = pat[i]
        if c == "*":
            if pat[i:i + 2] == "**":
                out.append(".*")
                i += 2
                if i < len(pat) and pat[i] == "/":
                    i += 1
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


def split_patterns(text):
    """'a/ , b.c' -> ['a/', 'b.c'] (the layer map writes grouped entries like that)."""
    return [norm_rel(p) for p in str(text).split(",") if norm_rel(p)]


def matches(pat, rel):
    if not pat:
        return False
    if is_glob(pat):
        return bool(glob_regex(pat + "**" if pat.endswith("/") else pat).match(rel))
    pl, rl = pat.lower(), rel.lower()
    if pat.endswith("/"):
        return rl.startswith(pl)
    return rl == pl or rl.startswith(pl + "/")


def specificity(pat):
    return (0 if is_glob(pat) else 1, len(pat))


def is_link(path):
    if os.path.islink(path):
        return True
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & REPARSE_POINT)


def walk_source(root):
    res = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SOURCE_SKIP_DIRS)
        for fn in sorted(files):
            res.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    return res


def walk_project(root):
    """Files of the new project: build folders, VCS folders and links are not part of it."""
    res = []
    for dirpath, dirs, files in os.walk(root):
        keep = []
        for d in sorted(dirs):
            full = os.path.join(dirpath, d)
            if d in PROJECT_SKIP_DIRS or is_link(full):
                continue
            if any(os.path.exists(os.path.join(full, m)) for m in BUILD_MARKERS):
                continue
            keep.append(d)
        dirs[:] = keep
        for fn in sorted(files):
            res.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    return res


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except (IOError, OSError):
        return None
    return h.hexdigest()


def read_json(path):
    with io.open(path, "r", encoding="utf-8") as f:
        return json.load(f)


# ----------------------------------------------------------------------------
# the map
# ----------------------------------------------------------------------------
def entry_targets(entry):
    tg = entry.get("target")
    items = [tg] if isinstance(tg, str) else (list(tg) if isinstance(tg, list) else [])
    return [norm_rel(t) for t in items if isinstance(t, str) and norm_rel(t)]


def validate_entries(path_map):
    """(entries, errors). An entry that cannot be used is reported and left out."""
    errors, entries = [], []
    if not isinstance(path_map, list):
        return entries, ["PATH_MAP_ENTRY: path_map must be a list"]
    for i, e in enumerate(path_map):
        tag = "path_map entry %d" % (i + 1)
        if not isinstance(e, dict):
            errors.append("PATH_MAP_ENTRY: %s is not an object" % tag)
            continue
        src = e.get("source")
        if not isinstance(src, str) or not split_patterns(src):
            errors.append("PATH_MAP_ENTRY: %s has no source" % tag)
            continue
        status = e.get("status")
        if status not in STATUSES:
            errors.append("PATH_MAP_ENTRY: %s ('%s') has status '%s' (use %s)"
                          % (tag, src, status, ", ".join(STATUSES)))
            continue
        reason = e.get("reason")
        if status in NEEDS_REASON and not (isinstance(reason, str) and reason.strip()):
            errors.append("PATH_MAP_REASON: %s ('%s') is %s and needs a reason" % (tag, src, status))
        targets = entry_targets(e)
        if status in ("moved", "replaced") and not targets:
            errors.append("PATH_MAP_TARGET: %s ('%s') is %s and needs a target" % (tag, src, status))
            continue
        if status == "moved" and len(targets) != 1:
            errors.append("PATH_MAP_TARGET: %s ('%s') is moved and needs exactly one target "
                          "(use replaced for one-to-many)" % (tag, src))
            continue
        if status in ("kept", "dropped") and e.get("target"):
            errors.append("PATH_MAP_TARGET: %s ('%s') is %s and must not name a target"
                          % (tag, src, status))
        entries.append({"index": i, "source": src, "status": status, "reason": reason or "",
                        "targets": targets, "patterns": split_patterns(src)})
    return entries, errors


def best_match(candidates, rel):
    """candidates: [(pattern, payload)]. The most specific match, or None."""
    best = None
    for pat, payload in candidates:
        if matches(pat, rel):
            if best is None or specificity(pat) > specificity(best[0]):
                best = (pat, payload)
    return best


def resolve_targets(entry, pat, rel):
    """Project-relative paths the source file `rel` ends up at, by this entry."""
    status = entry["status"]
    if status == "kept":
        return [rel]
    if status == "dropped":
        return []
    targets = entry["targets"]
    if status == "replaced":
        return list(targets)
    t = targets[0]
    if pat.endswith("/") or (not is_glob(pat) and rel.lower() != pat.lower()):
        base = pat if pat.endswith("/") else pat + "/"
        return [t.rstrip("/") + "/" + rel[len(base):]]
    if t.endswith("/"):
        return [t.rstrip("/") + "/" + os.path.basename(rel)]
    return [t]


def layer_candidates(lm):
    """[(pattern, action)] from a flat layer map ({files: [{path, layer, action}]})."""
    cands = []
    entries = []
    if isinstance(lm, dict):
        entries = lm.get("files") or lm.get("entries") or []
    elif isinstance(lm, list):
        entries = lm
    for e in entries:
        if not isinstance(e, dict):
            continue
        act = str(e.get("action") or "").strip().lower()
        if not act and "APPLICATION" in str(e.get("layer") or "").upper():
            act = "preserve"
        for pat in split_patterns(e.get("path") or e.get("file") or ""):
            cands.append((pat, act))
    return cands


# ----------------------------------------------------------------------------
# the check
# ----------------------------------------------------------------------------
class Report(object):
    def __init__(self, mode):
        self.mode = mode
        self.errors = []    # (code, message)
        self.warnings = []
        self.skipped = None
        self.counts = dict((s, 0) for s in STATUSES)
        self.implicit_dropped = 0
        self.unmapped = []
        self.total = 0
        self.rows = []          # one per entry for structure_map.md
        self.planned = set()    # project paths the map plans
        self.source_files = []
        self.new_files = 0

    def error(self, code, msg):
        self.errors.append((code, msg))

    def warn(self, code, msg):
        self.warnings.append((code, msg))

    @property
    def ok(self):
        return not self.errors

    def lines(self, kind):
        return ["%s: %s" % (c, m) for c, m in (self.errors if kind == "error" else self.warnings)]

    def planned_lower(self):
        return set(p.lower() for p in self.planned if not p.endswith("/"))


def run(out, source, project=None):
    """The whole check. project=None is the plan check, a folder the delivered check."""
    out = os.path.abspath(out)
    rep = Report("delivered" if project else "plan")
    if not source or not os.path.isdir(source):
        rep.skipped = "no source project folder (the source is an idea, or the path is unknown)"
        return rep
    source = os.path.abspath(source)
    mpath = os.path.join(out, "migration_manifest.json")
    if not os.path.isfile(mpath):
        rep.error("NO_MANIFEST", "migration_manifest.json not found in %s" % out)
        return rep
    try:
        manifest = read_json(mpath)
    except ValueError as exc:
        rep.error("NO_MANIFEST", "migration_manifest.json is not valid JSON: %s" % exc)
        return rep
    lm = None
    lpath = os.path.join(out, "layer_map.json")
    if os.path.isfile(lpath):
        try:
            lm = read_json(lpath)
        except ValueError:
            lm = None

    files = walk_source(source)
    rep.source_files = files
    rep.total = len(files)
    path_map = manifest.get("path_map") if isinstance(manifest, dict) else None
    if path_map is None:
        if files:
            rep.error("PATH_MAP_MISSING", "the manifest has no path_map; add one entry for every "
                      "source file or folder (kept, moved, replaced or dropped)")
        return rep
    entries, errs = validate_entries(path_map)
    for e in errs:
        code, msg = e.split(": ", 1)
        rep.error(code, msg)

    cands = [(pat, ent) for ent in entries for pat in ent["patterns"]]
    lcands = layer_candidates(lm) if lm is not None else []
    per_entry = dict((ent["index"], {"entry": ent, "files": 0}) for ent in entries)
    layer_conflicts = {}
    file_info = {}   # rel -> (status, entry or None, [targets])
    implicit = []

    for rel in files:
        hit = best_match(cands, rel)
        lhit = best_match(lcands, rel) if lcands else None
        action = lhit[1] if lhit else None
        if hit is None:
            if action == "drop":
                rep.counts["dropped"] += 1
                rep.implicit_dropped += 1
                implicit.append(rel)
                file_info[rel] = ("dropped", None, [])
                continue
            rep.unmapped.append(rel)
            continue
        pat, ent = hit
        status = ent["status"]
        targets = resolve_targets(ent, pat, rel)
        rep.counts[status] += 1
        per_entry[ent["index"]]["files"] += 1
        file_info[rel] = (status, ent, targets)
        rep.planned.update(targets)
        if action in LAYER_EXPECT and status not in LAYER_EXPECT[action]:
            key = (ent["source"], action, status)
            layer_conflicts[key] = layer_conflicts.get(key, 0) + 1

    for rel in rep.unmapped:
        rep.error("UNMAPPED", "no path_map entry covers source file %s" % rel)
    for (src, action, status), n in sorted(layer_conflicts.items()):
        rep.error("LAYER_CONFLICT", "path_map entry '%s' is %s for %d file(s) the layer map marks "
                  "%s; fix the map or the layer map through the plan gate" % (src, status, n, action))
    for ent in entries:
        if per_entry[ent["index"]]["files"] == 0:
            rep.warn("ENTRY_UNUSED", "path_map entry '%s' covers no source file (a typo, or a "
                     "more specific entry wins)" % ent["source"])

    # D3: a new file that replaces exactly one source file takes the old name when it makes sense.
    for ent in entries:
        if ent["status"] != "replaced" or len(ent["targets"]) != 1 or len(ent["patterns"]) != 1:
            continue
        pat, tgt = ent["patterns"][0], ent["targets"][0]
        if is_glob(pat) or pat.endswith("/") or tgt.endswith("/"):
            continue
        s_stem, s_ext = os.path.splitext(os.path.basename(pat))
        t_stem, t_ext = os.path.splitext(os.path.basename(tgt))
        if s_ext.lower() == t_ext.lower() and s_stem.lower() != t_stem.lower():
            rep.warn("RENAME_SUGGESTED", "'%s' is replaced one-to-one by '%s'; name the new file "
                     "after the old one when that makes sense, so the two trees diff cleanly"
                     % (pat, tgt))

    for ent in entries:
        info = per_entry[ent["index"]]
        rep.rows.append({"source": ent["source"], "status": ent["status"],
                         "target": ", ".join(ent["targets"]) if ent["targets"] else
                         ("(same path)" if ent["status"] == "kept" else ""),
                         "reason": ent["reason"], "files": info["files"]})
    if implicit:
        rep.rows.append({"source": "(%d file(s) the layer map drops)" % len(implicit),
                         "status": "dropped", "target": "", "reason": "layer map action drop",
                         "files": len(implicit)})

    if project:
        deliver_check(rep, project, file_info, per_entry)
    return rep


def deliver_check(rep, project, file_info, per_entry):
    project = os.path.abspath(project)
    if not os.path.isdir(project):
        rep.error("NO_PROJECT", "project folder not found: %s" % project)
        return
    pfiles = walk_project(project)
    plower = set(p.lower() for p in pfiles)
    by_base = {}
    for p in pfiles:
        by_base.setdefault(os.path.basename(p).lower(), []).append(p)

    def exists(rel):
        rel = rel.rstrip("/")
        full = os.path.join(project, *rel.split("/"))
        return os.path.exists(full) or rel.lower() in plower

    seen_replaced = set()
    planned = rep.planned_lower()
    for rel in sorted(file_info):
        status, ent, targets = file_info[rel]
        if status == "kept":
            if exists(rel):
                continue
            elsewhere = [p for p in by_base.get(os.path.basename(rel).lower(), [])
                         if p.lower() not in planned]
            if elsewhere:
                rep.error("UNEXPLAINED_MOVE", "%s is kept but is not at that path; it is at %s. "
                          "Move it back, or add a 'moved' entry with a reason"
                          % (rel, ", ".join(elsewhere[:3])))
            else:
                rep.error("MISSING_KEPT", "%s is kept but is not in the project (no entry says "
                          "it moved or was dropped)" % rel)
        elif status == "moved":
            for t in targets:
                if not exists(t):
                    rep.error("MISSING_MOVED", "%s should be at %s but that file is not in the "
                              "project" % (rel, t))
        elif status == "replaced" and ent is not None and ent["index"] not in seen_replaced:
            seen_replaced.add(ent["index"])
            for t in ent["targets"]:
                if t.endswith("/"):
                    prefix = t.lower()
                    if not any(p.startswith(prefix) for p in plower):
                        rep.error("MISSING_REPLACEMENT", "'%s' is replaced by %s but that folder "
                                  "has no files in the project" % (ent["source"], t))
                elif not exists(t):
                    rep.error("MISSING_REPLACEMENT", "'%s' is replaced by %s but that file is not "
                              "in the project" % (ent["source"], t))
        elif status == "dropped" and exists(rel):
            rep.warn("DROPPED_PRESENT", "%s is dropped but a file with that path is in the "
                     "project" % rel)
    planned = rep.planned_lower()
    rep.new_files = sum(1 for p in pfiles if p.lower() not in planned
                        and not any(t.endswith("/") and p.lower().startswith(t.lower())
                                    for t in rep.planned))


# ----------------------------------------------------------------------------
# the carry_in hook: where a preserved file goes
# ----------------------------------------------------------------------------
def carry_targets(out, source):
    """{source rel path (lower case): (status, [project paths])} for files the manifest maps.

    Used by carry_in.py to put a preserved file where the map says. Empty when the manifest
    has no path_map or cannot be read."""
    try:
        manifest = read_json(os.path.join(os.path.abspath(out), "migration_manifest.json"))
        entries, _ = validate_entries(manifest.get("path_map"))
        if not entries or not source or not os.path.isdir(source):
            return {}
        cands = [(pat, ent) for ent in entries for pat in ent["patterns"]]
        res = {}
        for rel in walk_source(source):
            hit = best_match(cands, rel)
            if hit:
                res[rel.lower()] = (hit[1]["status"], resolve_targets(hit[1], hit[0], rel))
        return res
    except (IOError, OSError, ValueError, AttributeError):
        return {}


# ----------------------------------------------------------------------------
# output
# ----------------------------------------------------------------------------
def summary(rep):
    total = rep.total or 0
    kept, moved = rep.counts["kept"], rep.counts["moved"]
    pct = lambda n: ("%.1f" % (100.0 * n / total)) if total else "0.0"
    return {
        "source_files": total,
        "kept": kept, "moved": moved,
        "replaced": rep.counts["replaced"], "dropped": rep.counts["dropped"],
        "implicit_dropped": rep.implicit_dropped, "unmapped": len(rep.unmapped),
        "kept_pct": pct(kept), "kept_or_moved_pct": pct(kept + moved),
    }


def tree_lines(paths, depth):
    root = {}
    for p in sorted(set(paths), key=lambda s: s.lower()):
        parts = [x for x in p.split("/") if x]
        if not parts:
            continue
        node = root
        last = len(parts) - 1
        for i, part in enumerate(parts):
            is_dir = i < last or p.endswith("/")
            if is_dir:
                node = node.setdefault(part + "/", {})
            else:
                node.setdefault(part, None)

    def count(node):
        n = 0
        for child in node.values():
            n += 1 if child is None else count(child)
        return n

    lines = []

    def walk(node, indent, level):
        for name in sorted(node, key=lambda s: s.lower()):
            child = node[name]
            if child is None:
                lines.append(indent + name)
            elif not child:
                lines.append(indent + name + " (new folder)")
            elif level + 1 >= depth:
                lines.append(indent + name + " (%d files)" % count(child))
            else:
                lines.append(indent + name)
                walk(child, indent + "  ", level + 1)

    walk(root, "", 0)
    return lines


def write_map(out, rep, depth):
    s = summary(rep)
    L = ["# Structure map (source project -> migrated project)", "",
         "Written by `structure_check.py plan`. The plan gate shows this with the layer map "
         "(CRITICAL RULE 21): accept it, or ask for a closer match to the source.", "",
         "## Retention summary", "",
         "| Source files | Kept | Moved | Replaced | Dropped | Not covered | Kept at the same path | Kept or moved |",
         "|---|---|---|---|---|---|---|---|",
         "| %d | %d | %d | %d | %d | %d | %s%% | %s%% |" % (
             s["source_files"], s["kept"], s["moved"], s["replaced"], s["dropped"], s["unmapped"],
             s["kept_pct"], s["kept_or_moved_pct"]), ""]
    if s["implicit_dropped"]:
        L += ["%d of the dropped files have no path_map entry; the layer map drops them." %
              s["implicit_dropped"], ""]
    L += ["## Map", "", "| Source | Status | Target | Files | Reason |", "|---|---|---|---|---|"]
    for r in rep.rows:
        L.append("| %s | %s | %s | %d | %s |" % (
            r["source"].replace("|", "/"), r["status"], r["target"].replace("|", "/"), r["files"],
            (r["reason"] or "").replace("|", "/")))
    after = [p for p in rep.planned]
    kept_before = [f for f in rep.source_files]
    L += ["", "## Before (source project, folders to depth %d)" % depth, "", "```"]
    L += tree_lines(kept_before, depth)
    L += ["```", "", "## After (planned paths of kept, moved and replaced files)", "", "```"]
    L += tree_lines(after, depth)
    L += ["```", ""]
    if rep.unmapped:
        L += ["## Source files with no entry", ""] + ["- " + p for p in rep.unmapped[:50]]
        if len(rep.unmapped) > 50:
            L.append("- ... and %d more" % (len(rep.unmapped) - 50))
        L.append("")
    text = "\n".join(L)
    return _write_in_dir(out, MAP_FILE, text)


def _write_in_dir(directory, name, text):
    """Write text to the fixed file name `name` inside `directory`.

    The folder is the user's output folder (--out); the file name is a constant
    and may not hold a path part, so the write cannot leave that folder.
    """
    if os.path.basename(name) != name:
        raise ValueError("file name must not contain a path: %r" % name)
    folder = os.path.realpath(directory)
    target = os.path.join(folder, name)
    with io.open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)
    return os.path.join(directory, name)


def render(rep):
    print("STRUCTURE_MODE=%s" % rep.mode)
    if rep.skipped:
        print("STRUCTURE_RESULT=skipped (%s)" % rep.skipped)
        return
    s = summary(rep)
    for key in ("source_files", "kept", "moved", "replaced", "dropped", "implicit_dropped",
                "unmapped", "kept_pct", "kept_or_moved_pct"):
        print("STRUCTURE_%s=%s" % (key.upper(), s[key]))
    if rep.mode == "delivered":
        print("STRUCTURE_NEW_FILES=%d" % rep.new_files)
    for kind, items in (("ERROR", rep.errors), ("WARN", rep.warnings)):
        per = {}
        for code, msg in items:
            per[code] = per.get(code, 0) + 1
            if per[code] <= MAX_PER_CODE:
                print("%s[%s]: %s" % (kind, code, msg))
        for code, n in sorted(per.items()):
            if n > MAX_PER_CODE:
                print("%s[%s]: ... and %d more" % (kind, code, n - MAX_PER_CODE))
    print("STRUCTURE_RESULT=%s" % ("pass" if rep.ok else "fail"))


# ----------------------------------------------------------------------------
# journal and paths
# ----------------------------------------------------------------------------
def journal_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import journal  # noqa
    return journal


def run_paths(out):
    """(source_project, project_dir) from run.init, or (None, None)."""
    try:
        j = journal_module().Journal(out)
        if not j.exists():
            return None, None
        events, _, _ = j.read()
        init = next((e for e in events if e["type"] == "run.init"), None)
        if not init:
            return None, None
        p = init["payload"].get("paths", {})
        return p.get("source_project"), p.get("project_dir")
    except Exception:
        return None, None


def event_payload(out, rep, project):
    """The payload of a structure.check event (also used by journal.py at phase.end)."""
    s = summary(rep)
    payload = {
        "scope": rep.mode,
        "result": "skipped" if rep.skipped else ("pass" if rep.ok else "fail"),
        "errors": len(rep.errors), "warnings": len(rep.warnings),
        "kept": s["kept"], "moved": s["moved"], "replaced": s["replaced"],
        "dropped": s["dropped"], "unmapped": s["unmapped"],
        "source_files": s["source_files"],
        "manifest_sha256": sha256_file(os.path.join(out, "migration_manifest.json")),
        "layer_map_sha256": sha256_file(os.path.join(out, "layer_map.json")),
        "first_errors": rep.lines("error")[:5],
    }
    if project:
        payload["project_hash"] = journal_module().tree_hash(project, skip_links=True)
    return payload


def journal_event(out, rep, project):
    """Record a script-only structure.check event when a journal exists. Never raises."""
    try:
        j = journal_module().Journal(out)
        if not j.exists():
            return False
        j.append("structure.check", "7.5" if project else "4",
                 event_payload(out, rep, project), src="script")
        return True
    except Exception as exc:
        print("WARN: structure.check not journaled: %s" % exc, file=sys.stderr)
        return False


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check the structure map of the migrated project")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("plan", help="check path_map against the source tree and the layer map")
    p.add_argument("--source")
    p.add_argument("--no-write", action="store_true", help="do not write structure_map.md")
    p.add_argument("--depth", type=int, default=3, help="folder depth of the trees (default 3)")
    p = sub.add_parser("delivered", help="also compare the map with the delivered project")
    p.add_argument("--source")
    p.add_argument("--project")
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return 2
    out = os.path.abspath(args.out)
    j_source, j_project = run_paths(out)
    source = args.source or j_source
    project = None
    if args.cmd == "delivered":
        project = args.project or j_project
        if not project:
            print("ERROR: project folder unknown (use --project)", file=sys.stderr)
            return 2
    rep = run(out, source, project)
    if args.cmd == "plan" and not args.no_write and not rep.skipped and \
            os.path.isfile(os.path.join(out, "migration_manifest.json")):
        print("STRUCTURE_MAP=%s" % write_map(out, rep, max(1, args.depth)))
    render(rep)
    journal_event(out, rep, project)
    return 0 if rep.ok else 1


if __name__ == "__main__":
    sys.exit(main())
