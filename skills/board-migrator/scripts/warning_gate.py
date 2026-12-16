#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - warning gate (compiler warnings written by the migration)
# =============================================================================
#
# Purpose: Read the compiler warnings in the log of the last build and decide
#          which of them the migration is responsible for. The gate does NOT
#          change compiler flags: they come from the SDK toolchain file
#          (cmake/toolchain/armgcc.cmake) and the project presets. The report
#          states which flags the build used (from compile_commands.json when the
#          build wrote it), so a reader sees which diagnostics were enabled.
#
# Input:   <project>/<config>/build.log (bm.py build writes it), GCC
#          diagnostics of the form
#              file:line:col: warning: text [-Wflag]
#          Repeated lines (a header seen from several sources) count once.
#
# Attribution, by the layer-map action of the file the warning points to:
#   author / replace / not in the map   counted in full (BLOCKING)
#   adapt                               counted only when the warned line differs
#                                       from the same-named source file; an
#                                       unchanged line is INHERITED
#   preserve (and byte-identical copies) information only: never edited
#   generated (Config Tools output)     information only
#   SDK and anything outside the project, and the "__repo__" link: information
#                                       only (read-only, not written here)
#
# Waiver:  A counted warning is waived only by an APPROVED record in
#          output/deviations.md that names the file, covers the line and, when it
#          has a "flag" field, the same -W flag (see deviations.py for the format
#          and the approval rule). Nothing else waives a warning.
#
# Warnings the log shows without a file and line (linker, driver) are counted as
# UNATTRIBUTED and reported, but they do not block.
#
# Standard library only. Python 3.8+.
#
# Usage:
#   python warning_gate.py [--out DIR] [--project DIR] [--source DIR] [--config NAME]
#                          [--log FILE] [--layer-map FILE] [--deviations FILE]
#                          [--compile-commands FILE] [--report FILE]
#                          [--phase 7|7.5] [--no-journal]
#
#   --config   build configuration (default debug); the log is <project>/<config>/build.log
#
# Output (KEY=VALUE, then findings, then RESULT):
#   WG_PROJECT, WG_LOG, WG_LOG_SHA256, WG_WARNINGS_TOTAL, WG_BLOCKING, WG_WAIVED,
#   WG_INHERITED, WG_PRESERVE, WG_GENERATED, WG_SDK, WG_UNATTRIBUTED, WG_FLAGS,
#   WG_REPORT
#   ERROR[WG_WARNING]: file:line:col: text [flag]   a counted, not waived warning
#   WAIVED[D-001]: file:line: text                   waived by an approved deviation
#   WARN[CODE]: text
#   RESULT=pass|fail
#
# Error codes: WG_WARNING, WG_LOG_MISSING, WG_LOG_UNREADABLE, WG_LAYER_MAP_UNREADABLE.
# Warning codes: WG_NO_LAYER_MAP, WG_NO_COMPILE_COMMANDS, WG_DEVIATIONS_INVALID.
#
# Exit codes: 0 pass, 1 blocking warnings or no log, 2 usage (no project folder).
#
# When a journal exists the script records a script-only event "warning.gate"
# (counts, the hash of the log it read, the hash of the project tree).
# =============================================================================

import argparse
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import carry_in  # noqa: E402
import deviations  # noqa: E402
import stub_scan  # noqa: E402

REPORT_NAME = "warning_gate.md"
LINK_DIRS = ("__repo__",)
WARN_RX = re.compile(
    r"^(?P<file>(?:[A-Za-z]:)?[^:\n]+?):(?P<line>\d+):(?:(?P<col>\d+):)?\s*warning:\s*"
    r"(?P<text>.*?)\s*$")
FLAG_RX = re.compile(r"\s*\[(-W[^\]\s]+)\]\s*$")
ANY_WARNING_RX = re.compile(r"\bwarning:")
FLAG_TOKEN_RX = re.compile(r"^(?:-W\S*|-std=\S+|-O\S*)$")
MAX_LISTED = 50


def norm(path):
    return os.path.normcase(os.path.abspath(path))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def parse_log(text):
    """Return (warnings, unattributed, cmake_warnings).

    warnings : list of dicts (file, line, col, text, flag), duplicates removed,
               in order of first appearance."""
    warnings, seen = [], set()
    unattributed = 0
    cmake_warnings = 0
    for raw in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        line = raw.rstrip()
        if line.startswith("CMake Warning"):
            cmake_warnings += 1
            continue
        m = WARN_RX.match(line)
        if m:
            body = m.group("text")
            fm = FLAG_RX.search(body)
            flag = fm.group(1) if fm else ""
            if fm:
                body = body[:fm.start()]
            key = (m.group("file"), m.group("line"), m.group("col") or "", flag, body)
            if key in seen:
                continue
            seen.add(key)
            warnings.append({"file": m.group("file"), "line": int(m.group("line")),
                             "col": int(m.group("col")) if m.group("col") else 0,
                             "text": body, "flag": flag})
        elif ANY_WARNING_RX.search(line):
            unattributed += 1
    return warnings, unattributed, cmake_warnings


def build_flags(cc_path):
    """The distinct -W, -std and -O flags of the compile commands, sorted."""
    flags = set()
    try:
        with open(cc_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (IOError, OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    for entry in data:
        if not isinstance(entry, dict):
            continue
        args = entry.get("arguments")
        if not isinstance(args, list):
            args = str(entry.get("command") or "").split()
        for tok in args:
            if FLAG_TOKEN_RX.match(str(tok)):
                flags.add(str(tok))
    return sorted(flags)


class Gate(object):
    def __init__(self, out, project, source, lm, build_dir):
        self.project = project
        self.build_dir = build_dir
        self.root = norm(project)
        self.scanner = stub_scan.Scanner(out, project, source, lm, [], [])
        self.line_cache = {}

    def resolve(self, path):
        """Absolute path of a file named in the log (ninja runs in the build dir)."""
        p = path.replace("\\", "/") if os.sep == "/" and ":" not in path[:2] else path
        if os.path.isabs(p):
            return os.path.abspath(p)
        for base in (self.build_dir, self.project):
            cand = os.path.join(base, p)
            if os.path.exists(cand):
                return os.path.abspath(cand)
        return os.path.abspath(os.path.join(self.build_dir, p))

    def relative(self, full):
        """Project-relative posix path, or None when the file is outside the project
        or inside a link folder (the SDK)."""
        n = norm(full)
        if n != self.root and not n.startswith(self.root + os.sep):
            return None
        rel = os.path.relpath(full, self.project).replace("\\", "/")
        if rel.split("/")[0] in LINK_DIRS:
            return None
        return rel

    def lines_of(self, full):
        if full not in self.line_cache:
            try:
                with open(full, "rb") as f:
                    raw = f.read()
                text = raw.decode("utf-8", "replace").replace("\r\n", "\n").replace("\r", "\n")
                self.line_cache[full] = (raw, text.split("\n"))
            except (IOError, OSError):
                self.line_cache[full] = (None, [])
        return self.line_cache[full]

    def classify(self, warn):
        """Return (class, project-relative path or None)."""
        full = self.resolve(warn["file"])
        rel = self.relative(full)
        if rel is None:
            return "sdk", None
        sc = self.scanner
        raw, lines = self.lines_of(full)
        if rel.lower() in sc.preserve_skip:
            return "preserve", rel
        if raw is not None and sha256_bytes(raw) in sc.preserve_hashes:
            return "preserve", rel
        if raw is not None and stub_scan.is_generated(raw.decode("utf-8", "replace")):
            return "generated", rel
        cands = sc.adapt_by_base.get(os.path.basename(rel).lower())
        if cands:
            warned = stub_scan.norm_line(lines[warn["line"] - 1]) \
                if 1 <= warn["line"] <= len(lines) else None
            for cand in sorted(cands):
                info = sc.source_scan(cand)
                if info and warned is not None and warned in info["lines"]:
                    return "adapt_inherited", rel
            return "adapt_changed", rel
        return "author", rel


def build_report(project, log, log_sha, flags, counts, blocking, waived, inherited, others,
                 extra_blocking):
    L = []
    a = L.append
    a("# Warning gate")
    a("")
    a("Generated by scripts/warning_gate.py. Do not edit by hand.")
    a("")
    a("The gate reads the compiler warnings in the build log. It does not change compiler")
    a("flags; they come from the SDK toolchain file and the project presets. Warnings in files")
    a("the migration did not write (preserve, generated, SDK) are listed for information.")
    a("")
    a("- Project: `%s`" % project.replace("\\", "/"))
    a("- Log: `%s`" % (log or "-").replace("\\", "/"))
    a("- Log SHA-256: `%s`" % (log_sha or "-"))
    a("- Warnings in the log (distinct): %d" % counts["total"])
    a("- Blocking: %d" % (len(blocking) + len(extra_blocking)))
    a("- Waived by an approved deviation: %d" % len(waived))
    a("- Inherited (unchanged line of an adapted file): %d" % counts["adapt_inherited"])
    a("- Preserved files: %d" % counts["preserve"])
    a("- Generated files: %d" % counts["generated"])
    a("- SDK and outside the project: %d" % counts["sdk"])
    a("- Not attributable to a file (linker, driver): %d" % counts["unattributed"])
    a("- CMake warnings: %d" % counts["cmake"])
    if flags is None:
        a("- Compiler flags used: unknown (no compile_commands.json)")
    else:
        a("- Compiler flags used: `%s`" % (" ".join(flags) or "(none of -W, -std, -O)"))
        if "-Werror" in flags:
            a("- Note: the build uses -Werror, so a warning normally fails the build itself.")
    a("")

    def table(title, rows, cols):
        a("## %s" % title)
        a("")
        if not rows:
            a("None.")
            a("")
            return
        a("| " + " | ".join(cols) + " |")
        a("|" + "|".join("---" for _ in cols) + "|")
        for r in rows[:MAX_LISTED]:
            a("| " + " | ".join(stub_scan.display(str(c)) for c in r) + " |")
        if len(rows) > MAX_LISTED:
            a("")
            a("... and %d more." % (len(rows) - MAX_LISTED))
        a("")

    table("Blocking warnings",
          [(w["rel"], w["line"], w["flag"] or "-", w["text"]) for w in blocking]
          + [("-", 0, c, t) for c, t in extra_blocking],
          ("File", "Line", "Flag", "Text"))
    table("Waived by an approved deviation",
          [(w["rel"], w["line"], w["flag"] or "-", w["waiver"]) for w in waived],
          ("File", "Line", "Flag", "Deviation"))
    table("Inherited from the source (adapted files)",
          [(w["rel"], w["line"], w["flag"] or "-", w["text"]) for w in inherited],
          ("File", "Line", "Flag", "Text"))
    table("Information only (preserve, generated, SDK)",
          [(w["class"], w["rel"] or w["file"], w["line"], w["flag"] or "-") for w in others],
          ("Kind", "File", "Line", "Flag"))
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Gate on the compiler warnings of the last build")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    ap.add_argument("--project")
    ap.add_argument("--source")
    ap.add_argument("--config", default="debug")
    ap.add_argument("--log")
    ap.add_argument("--layer-map")
    ap.add_argument("--deviations")
    ap.add_argument("--compile-commands")
    ap.add_argument("--report")
    ap.add_argument("--phase", default="7")
    ap.add_argument("--no-journal", action="store_true")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    st = carry_in.read_state(out)
    j_source, j_project = carry_in.run_paths(out)
    project = stub_scan.pick_dir(args.project, st.get("project"), j_project)
    source = stub_scan.pick_dir(args.source, st.get("source"), j_source)
    if not project or not os.path.isdir(project):
        print("ERROR[WG_PROJECT_MISSING]: project folder not found (use --project)")
        print("RESULT=fail")
        return 2

    build_dir = os.path.join(project, args.config)
    log = os.path.abspath(args.log or os.path.join(build_dir, "build.log"))
    if args.log:
        build_dir = os.path.dirname(log)
    extra_blocking, warns = [], []
    lm_path = args.layer_map or os.path.join(out, "layer_map.json")
    lm, lm_problem = stub_scan.load_layer_map(lm_path)
    if lm_problem == "STUB_NO_LAYER_MAP":
        warns.append(("WG_NO_LAYER_MAP", "no layer map at %s: every file in the project counts "
                      "as written by the migration" % lm_path))
    elif lm_problem:
        extra_blocking.append(("WG_LAYER_MAP_UNREADABLE", "cannot read the layer map %s" % lm_path))

    log_text, log_sha = "", None
    if not os.path.isfile(log):
        extra_blocking.append(("WG_LOG_MISSING", "no build log at %s (run bm.py build)"
                               % log))
    else:
        try:
            with open(log, "rb") as f:
                raw = f.read()
            log_sha = sha256_bytes(raw)
            log_text = raw.decode("utf-8", "replace")
        except (IOError, OSError) as e:
            extra_blocking.append(("WG_LOG_UNREADABLE", "cannot read %s: %s" % (log, e)))

    cc_path = os.path.abspath(args.compile_commands
                              or os.path.join(os.path.dirname(log), "compile_commands.json"))
    flags = build_flags(cc_path) if os.path.isfile(cc_path) else None
    if flags is None:
        warns.append(("WG_NO_COMPILE_COMMANDS", "no compile_commands.json next to the log: the "
                      "compiler flags of the build are not listed"))

    dev_path = os.path.abspath(args.deviations or os.path.join(out, deviations.DEV_FILE))
    records, dev_problems = deviations.load(dev_path)
    for ln, text in dev_problems:
        warns.append(("WG_DEVIATIONS_INVALID", "%s line %d: %s" % (deviations.DEV_FILE, ln, text)))
    try:
        events = deviations.load_events(out)
    except Exception:
        events = []
    approved = deviations.approved_records(records, events)

    warnings, unattributed, cmake_warnings = parse_log(log_text)
    gate = Gate(out, project, source, lm, build_dir)
    counts = {"total": len(warnings), "adapt_inherited": 0, "preserve": 0, "generated": 0,
              "sdk": 0, "unattributed": unattributed, "cmake": cmake_warnings}
    blocking, waived, inherited, others = [], [], [], []
    for w in warnings:
        kind, rel = gate.classify(w)
        w["class"], w["rel"] = kind, rel
        if kind in ("preserve", "generated", "sdk"):
            counts[kind] += 1
            others.append(w)
        elif kind == "adapt_inherited":
            counts["adapt_inherited"] += 1
            inherited.append(w)
        else:
            rec = deviations.waiver_for(approved, rel, w["line"], w["flag"])
            if rec is not None:
                w["waiver"] = rec["id"]
                waived.append(w)
            else:
                blocking.append(w)
    key = lambda w: (w["rel"] or w["file"], w["line"], w["flag"])  # noqa: E731
    for lst in (blocking, waived, inherited, others):
        lst.sort(key=key)

    report_path = os.path.abspath(args.report or os.path.join(out, REPORT_NAME))
    report = build_report(project, log, log_sha, flags, counts, blocking, waived, inherited,
                          others, extra_blocking)
    stub_scan.write_atomic(report_path, report)
    report_sha = sha256_bytes(report.encode("ascii", "replace"))

    n_block = len(blocking) + len(extra_blocking)
    print("WG_PROJECT=%s" % project)
    print("WG_LOG=%s" % log)
    print("WG_LOG_SHA256=%s" % (log_sha or ""))
    print("WG_WARNINGS_TOTAL=%d" % counts["total"])
    print("WG_BLOCKING=%d" % n_block)
    print("WG_WAIVED=%d" % len(waived))
    print("WG_INHERITED=%d" % counts["adapt_inherited"])
    print("WG_PRESERVE=%d" % counts["preserve"])
    print("WG_GENERATED=%d" % counts["generated"])
    print("WG_SDK=%d" % counts["sdk"])
    print("WG_UNATTRIBUTED=%d" % unattributed)
    print("WG_FLAGS=%s" % ("unknown" if flags is None else " ".join(flags)))
    print("WG_REPORT=%s" % report_path)
    for code, text in extra_blocking:
        print("ERROR[%s]: %s" % (code, text))
    for w in blocking:
        print("ERROR[WG_WARNING]: %s:%d:%d: %s [%s]" % (w["rel"], w["line"], w["col"], w["text"],
                                                       w["flag"] or "no flag"))
    for w in waived:
        print("WAIVED[%s]: %s:%d: %s" % (w["waiver"], w["rel"], w["line"], w["text"]))
    for code, text in warns:
        print("WARN[%s]: %s" % (code, text))
    result = "fail" if n_block else "pass"
    print("RESULT=%s" % result)

    if not args.no_journal:
        try:
            import journal  # noqa
            jr = journal.Journal(out)
            if jr.exists():
                jr.append("warning.gate", args.phase, {
                    "result": result, "blocking": n_block, "waived": len(waived),
                    "inherited": counts["adapt_inherited"], "preserve": counts["preserve"],
                    "generated": counts["generated"], "sdk": counts["sdk"],
                    "unattributed": unattributed, "total": counts["total"],
                    "log": log.replace("\\", "/"), "log_sha256": log_sha,
                    "flags": flags, "report": os.path.basename(report_path),
                    "report_sha256": report_sha,
                    "project_hash": journal.tree_hash(project, skip_links=True),
                    "first_blocking": [{"file": w["rel"], "line": w["line"], "flag": w["flag"]}
                                       for w in blocking[:50]]
                    + [{"file": "-", "line": 0, "flag": c} for c, _t in extra_blocking],
                }, src="script")
        except Exception as e:  # never let bookkeeping break the gate
            print("WARN: not journaled: %s" % e, file=sys.stderr)
    return 1 if n_block else 0


if __name__ == "__main__":
    sys.exit(main())
