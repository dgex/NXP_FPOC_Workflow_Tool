#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - carry preserved files into the new project, byte for byte
# =============================================================================
#
# Purpose: Files that the layer map marks action=preserve (normally the
#          APPLICATION layer) must reach the new project UNCHANGED. Retyping a
#          file with an editor tool silently alters line endings, whitespace
#          and comments. This script copies the file as raw bytes, records the
#          SHA-256 of source and destination, and can re-check them later.
#
#          The 7.5 phase gate in journal.py calls check() from this module, so
#          a preserved file that was retyped or edited cannot get through.
#
# Trust model: like journal.py this is an audit and guard aid, not a security
#          boundary. Events written here carry src="script".
#
# Standard library only. Python 3.8+.
#
# Where a file goes: --map SRC=DST, else --dest-subdir, else the manifest path_map
# (kept = same path, moved = its target), else the same relative path.
#
# Usage:
#   python carry_in.py [--out DIR] plan
#   python carry_in.py [--out DIR] copy (--all | --files A B ...) [--project DIR]
#                      [--source DIR] [--dest-subdir D] [--map SRC=DST ...] [--force]
#   python carry_in.py [--out DIR] verify [--project DIR] [--source DIR]
#
# A preserved file that really must be edited is a STOP-and-confirm decision.
# After the user agrees, record it with
#   journal.py decision --topic "app_edit:<source-relative-path>" --answer "<verbatim>"
# and verify will no longer compare that one file (it must still exist).
#
# Exit codes: 0 ok | 1 refused or verification failed | 2 usage | 3 no layer map
# =============================================================================

import argparse
import hashlib
import json
import os
import re
import shutil
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
CARRY_FILE = "carry_in.json"
SKIP_DIRS = (".git", ".boardmig", "__pycache__")
WILDCARDS = ("*", "?")


class CarryError(Exception):
    pass


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except (IOError, OSError):
        return None
    return h.hexdigest()


def norm_rel(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def is_glob(p):
    return any(c in p for c in WILDCARDS)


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


def walk_rel(root):
    """Posix relative paths of every file under root (build/VCS dirs skipped)."""
    res = []
    for dirpath, dirs, files in os.walk(root):
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS)
        for fn in sorted(files):
            res.append(os.path.relpath(os.path.join(dirpath, fn), root).replace("\\", "/"))
    return res


def inside(base, target):
    base = os.path.abspath(base)
    target = os.path.abspath(target)
    return target == base or target.startswith(base + os.sep)


# ----------------------------------------------------------------------------
# layer map
# ----------------------------------------------------------------------------
def load_layer_map(out):
    path = os.path.join(out, "layer_map.json")
    if not os.path.isfile(path):
        raise CarryError("layer_map.json not found in %s" % out)
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def preserve_patterns(lm):
    """Source-relative paths or globs whose action is 'preserve'.

    Supports the flat schema (files: [{path, layer, action}]) and the nested one
    (layers: [{layer, action, globs, files}]). An APPLICATION entry with no
    action defaults to preserve."""
    pats = []

    def consider(layer, action, items):
        act = str(action or "").strip().lower()
        if not act and "APPLICATION" in str(layer or "").upper():
            act = "preserve"
        if act != "preserve":
            return
        for p in items or []:
            if p:
                pats.append(norm_rel(p))

    if isinstance(lm, dict) and isinstance(lm.get("layers"), list):
        for lyr in lm["layers"]:
            if isinstance(lyr, dict):
                consider(lyr.get("layer"), lyr.get("action"),
                         list(lyr.get("globs") or []) + list(lyr.get("files") or []))
    entries = []
    if isinstance(lm, dict):
        entries = lm.get("files") or lm.get("entries") or []
    elif isinstance(lm, list):
        entries = lm
    for e in entries:
        if isinstance(e, dict):
            consider(e.get("layer"), e.get("action"), [e.get("path") or e.get("file")])
    return sorted(set(pats))


def expand(patterns, source):
    """Expand globs against the source tree; literal paths are kept as they are."""
    rels = set()
    tree = None
    for p in patterns:
        p = norm_rel(p)
        if not is_glob(p):
            rels.add(p)
            continue
        if not source or not os.path.isdir(source):
            raise CarryError("pattern '%s' needs the source project directory (--source)" % p)
        if tree is None:
            tree = walk_rel(source)
        rx = glob_regex(p)
        rels.update(r for r in tree if rx.match(r))
    return sorted(rels)


# ----------------------------------------------------------------------------
# run context and state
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


def structure_targets(out, source):
    """Where the manifest path_map puts each source file (CRITICAL RULE 21); {} without one."""
    try:
        if HERE not in sys.path:
            sys.path.insert(0, HERE)
        import structure_check  # noqa
        return structure_check.carry_targets(out, source)
    except Exception:
        return {}


def state_path(out):
    return os.path.join(out, ".boardmig", CARRY_FILE)


def read_state(out):
    try:
        with open(state_path(out), "r", encoding="utf-8") as f:
            st = json.load(f)
        if isinstance(st, dict) and isinstance(st.get("files"), dict):
            return st
    except (IOError, OSError, ValueError):
        pass
    return {"source": None, "project": None, "files": {}}


def write_state(out, st):
    os.makedirs(os.path.dirname(state_path(out)), exist_ok=True)
    tmp = state_path(out) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(st, f, indent=2, sort_keys=True)
    os.replace(tmp, state_path(out))


def journal_append(out, etype, payload):
    """Best effort: record the event when a journal exists."""
    try:
        jm = journal_module()
        j = jm.Journal(out)
        if j.exists():
            j.append(etype, "7", payload, src="script")
    except Exception as e:  # never let bookkeeping break the copy
        print("WARN: not journaled: %s" % e, file=sys.stderr)


# ----------------------------------------------------------------------------
# the check used by the CLI and by the journal gate
# ----------------------------------------------------------------------------
def check(out, source=None, project=None, waived=()):
    """Compare every preserve-marked file with what was carried.

    Returns {"ok": bool, "files": int, "failures": [str], "waived": [str]}."""
    out = os.path.abspath(out)
    try:
        lm = load_layer_map(out)
    except (CarryError, ValueError) as e:
        return {"ok": False, "files": 0, "failures": [str(e)], "waived": []}
    st = read_state(out)
    source = source or st.get("source")
    project = project or st.get("project")
    try:
        rels = expand(preserve_patterns(lm), source)
    except CarryError as e:
        return {"ok": False, "files": 0, "failures": [str(e)], "waived": []}
    waived_l = set(norm_rel(w).lower() for w in waived)
    failures, skipped = [], []
    for rel in rels:
        entry = st["files"].get(rel)
        is_waived = rel.lower() in waived_l
        if entry is None:
            if is_waived:
                skipped.append(rel)
                continue
            failures.append("not carried in: %s (use carry_in.py copy)" % rel)
            continue
        dst = os.path.join(project or "", entry["dst"])
        have = sha256_file(dst)
        if have is None:
            failures.append("destination missing: %s" % entry["dst"])
            continue
        if is_waived:
            skipped.append(rel)
            continue
        if have != entry["sha256"]:
            failures.append("changed after it was carried: %s (replace it with "
                            "'carry_in.py copy --force', or get an app_edit decision)" % rel)
            continue
        if source:
            src_sha = sha256_file(os.path.join(source, rel))
            if src_sha is not None and src_sha != entry["sha256"]:
                failures.append("source changed since it was carried: %s" % rel)
    return {"ok": not failures, "files": len(rels), "failures": failures, "waived": skipped}


def waived_from_events(events):
    out = set()
    for e in events:
        if e["type"] == "decision":
            topic = str(e["payload"].get("topic") or "")
            if topic.startswith("app_edit:"):
                out.add(norm_rel(topic[len("app_edit:"):]))
    return out


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------
def resolve_dirs(args, st):
    j_source, j_project = run_paths(args.out)
    source = args.source or st.get("source") or j_source
    project = args.project or st.get("project") or j_project
    return (os.path.abspath(source) if source else None,
            os.path.abspath(project) if project else None)


def cmd_plan(args):
    out = os.path.abspath(args.out)
    st = read_state(out)
    source, _ = resolve_dirs(args, st)
    rels = expand(preserve_patterns(load_layer_map(out)), source)
    print("PRESERVE_COUNT=%d" % len(rels))
    for rel in rels:
        e = st["files"].get(rel)
        print("%s  %s" % ("carried " if e else "pending ", rel))
    return 0


def cmd_copy(args):
    out = os.path.abspath(args.out)
    st = read_state(out)
    source, project = resolve_dirs(args, st)
    if not source or not os.path.isdir(source):
        print("ERROR: source project directory not found (use --source)", file=sys.stderr)
        return 2
    if not project:
        print("ERROR: project directory unknown (use --project)", file=sys.stderr)
        return 2
    allowed = expand(preserve_patterns(load_layer_map(out)), source)
    allowed_l = dict((r.lower(), r) for r in allowed)
    if args.all:
        wanted = list(allowed)
    elif args.files:
        wanted = [allowed_l.get(r.lower(), r) for r in expand(args.files, source)]
    else:
        print("ERROR: give --all or --files", file=sys.stderr)
        return 2
    if not wanted:
        print("ERROR: nothing to copy (the layer map has no preserve files)", file=sys.stderr)
        return 1
    maps = {}
    for m in args.map or []:
        if "=" not in m:
            print("ERROR: --map expects SRC=DST, got '%s'" % m, file=sys.stderr)
            return 2
        a, b = m.split("=", 1)
        maps[norm_rel(a).lower()] = norm_rel(b)

    map_targets = structure_targets(out, source)
    problems, plan = [], []
    for rel in wanted:
        if rel.lower() not in allowed_l:
            problems.append("%s: not marked preserve in layer_map.json (change the layer map "
                            "through the Phase 3/4 gate; never copy around it)" % rel)
            continue
        rel = allowed_l[rel.lower()]
        src = os.path.join(source, rel)
        if not inside(source, src) or not os.path.isfile(src):
            problems.append("%s: source file not found" % rel)
            continue
        dst_rel = maps.get(rel.lower())
        if dst_rel is None and not args.dest_subdir:
            mapped = map_targets.get(rel.lower())
            if mapped and mapped[0] in ("kept", "moved") and len(mapped[1]) == 1:
                dst_rel = mapped[1][0]
        if dst_rel is None:
            dst_rel = norm_rel(args.dest_subdir + "/" + rel) if args.dest_subdir else rel
        dst = os.path.join(project, dst_rel)
        if not inside(project, dst):
            problems.append("%s: destination escapes the project directory" % dst_rel)
            continue
        src_sha = sha256_file(src)
        action = "copy"
        if os.path.exists(dst):
            if sha256_file(dst) == src_sha:
                action = "unchanged"
            elif args.force:
                action = "replace"
            else:
                problems.append("%s: destination exists and differs from the source (a retyped "
                                "copy?). Re-run with --force to replace it with the verbatim "
                                "source." % dst_rel)
                continue
        plan.append((rel, src, dst_rel, dst, src_sha, action))
    if problems:
        for p in problems:
            print("  REFUSED " + p)
        print("CARRY_COPY=refused")
        return 1

    carried = {}
    for rel, src, dst_rel, dst, src_sha, action in plan:
        if action != "unchanged":
            os.makedirs(os.path.dirname(dst) or ".", exist_ok=True)
            shutil.copyfile(src, dst)
            if sha256_file(dst) != src_sha:
                print("ERROR: copy verification failed for %s" % dst_rel, file=sys.stderr)
                return 1
        st["files"][rel] = {"dst": dst_rel, "sha256": src_sha,
                            "size": os.path.getsize(dst),
                            "carried_at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())}
        carried[rel] = {"dst": dst_rel, "sha256": src_sha, "action": action}
        print("  %-9s %s -> %s" % (action.upper(), rel, dst_rel))
    st["source"], st["project"] = source, project
    write_state(out, st)
    journal_append(out, "carry.copy", {"count": len(carried), "files": carried})
    print("CARRY_COPY=ok")
    print("CARRY_COPIED=%d" % len(carried))
    return 0


def cmd_verify(args):
    out = os.path.abspath(args.out)
    st = read_state(out)
    source, project = resolve_dirs(args, st)
    waived = set()
    try:
        j = journal_module().Journal(out)
        if j.exists():
            events, _, _ = j.read()
            waived = waived_from_events(events)
    except Exception:
        pass
    res = check(out, source=source, project=project, waived=waived)
    print("CARRY_FILES=%d" % res["files"])
    for w in res["waived"]:
        print("  WAIVED  %s (user approved an edit)" % w)
    for f in res["failures"]:
        print("  FAIL    " + f)
    journal_append(out, "carry.verify",
                   {"result": "ok" if res["ok"] else "fail", "files": res["files"],
                    "failures": res["failures"][:20], "waived": res["waived"]})
    if res["ok"]:
        print("CARRY_VERIFY=ok")
        return 0
    print("CARRY_VERIFY=fail")
    return 1


def build_parser():
    ap = argparse.ArgumentParser(description="Carry preserved source files into the new project")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("plan", help="list the preserve-marked files and their status")
    p.add_argument("--source")
    p.add_argument("--project")
    p.set_defaults(fn=cmd_plan)

    p = sub.add_parser("copy", help="copy preserve-marked files byte for byte")
    p.add_argument("--all", action="store_true")
    p.add_argument("--files", nargs="+")
    p.add_argument("--source")
    p.add_argument("--project")
    p.add_argument("--dest-subdir", help="put files under this folder of the new project")
    p.add_argument("--map", action="append", help="SRC=DST for one file (repeatable)")
    p.add_argument("--force", action="store_true",
                   help="replace a destination file that differs from the source")
    p.set_defaults(fn=cmd_copy)

    p = sub.add_parser("verify", help="re-hash everything that was carried")
    p.add_argument("--source")
    p.add_argument("--project")
    p.set_defaults(fn=cmd_verify)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    try:
        return args.fn(args)
    except CarryError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 3 if "layer_map.json" in str(e) else 1


if __name__ == "__main__":
    sys.exit(main())
