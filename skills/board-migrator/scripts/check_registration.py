#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - registration check (every source file is really built)
# =============================================================================
#
# Purpose: A .c, .cpp or .S file that sits in the project folder but is not
#          registered in the build compiles to nothing: the feature it holds is
#          silently missing from the firmware, and the build still passes. This
#          check finds those files.
#
# Primary check:  <project>/<config>/compile_commands.json. The MCUXpresso CMake
#          build writes it, and it lists every source file the compiler really
#          ran on. A project source file that is not in the list is NOT BUILT.
# Fallback (no compile_commands.json): a textual search of the project's
#          CMakeLists.txt and *.cmake files for the file's path. When those files
#          use file(GLOB ...), a file that is not named cannot be judged and is
#          reported as UNVERIFIED (not blocking). The result then says
#          "textual", because a textual match is weaker evidence than the
#          compiler's own list.
#
# Scope:   .c .cc .cpp .cxx .s .S files under the project. Build folders, links
#          (the "__repo__" link to the read-only EVK SDK) and VCS folders are not
#          entered. Headers are not checked (they are not compiled).
#
# Exception: a source file that is intentionally not part of the build (a
#          template, a file for another core) carries, in its first 40 lines,
#              /* boardmig: not-built reason="..." */
#          The reason is printed and written to the report. A marker without a
#          reason is blocking.
#
# Standard library only. Python 3.8+.
#
# Usage:
#   python check_registration.py [--out DIR] [--project DIR] [--config NAME]
#                                [--compile-commands FILE] [--report FILE]
#                                [--phase 7|7.5] [--no-journal]
#
# Output (KEY=VALUE, then findings, then RESULT):
#   REG_PROJECT, REG_CONFIG, REG_MODE (compile_commands|textual|textual-glob),
#   REG_SOURCE_FILES, REG_BUILT, REG_NOT_BUILT, REG_ALLOWED, REG_UNVERIFIED,
#   REG_REPORT
#   ERROR[REG_NOT_BUILT]: file: text          blocking
#   ERROR[REG_NOT_BUILT_NO_REASON]: file: text
#   ALLOWED[REG_NOT_BUILT]: file: reason
#   WARN[CODE]: text
#   RESULT=pass|fail
#
# Error codes: REG_NOT_BUILT, REG_NOT_BUILT_NO_REASON, REG_NO_SOURCES.
# Warning codes: REG_NO_COMPILE_COMMANDS, REG_COMPILE_COMMANDS_UNREADABLE,
#   REG_GLOB_USED, REG_UNVERIFIED, REG_NO_CMAKE_FILES.
#
# Exit codes: 0 pass, 1 files not built, 2 usage (no project folder).
#
# When a journal exists the script records a script-only event
# "registration.check" (counts, mode, hash of compile_commands.json, hash of the
# project tree).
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
import stub_scan  # noqa: E402

SOURCE_EXT = (".c", ".cc", ".cpp", ".cxx", ".s")
CMAKE_EXT = (".cmake", "cmakelists.txt")
REPORT_NAME = "registration_check.md"
HEAD_LINES = 40
NOT_BUILT_RX = re.compile(r"boardmig:\s*not-built(?:\s+reason\s*=\s*\"([^\"]*)\")?")
GLOB_RX = re.compile(r"\bfile\s*\(\s*GLOB", re.I)


def norm(path):
    return os.path.normcase(os.path.abspath(path))


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def compiled_files(cc_path):
    """Set of normalised absolute paths in a compile_commands.json, or None."""
    try:
        with open(cc_path, "r", encoding="utf-8") as f:
            data = json.load(f)
    except (IOError, OSError, ValueError):
        return None
    if not isinstance(data, list):
        return None
    files = set()
    for entry in data:
        if not isinstance(entry, dict) or not entry.get("file"):
            continue
        path = str(entry["file"])
        if not os.path.isabs(path):
            path = os.path.join(str(entry.get("directory") or ""), path)
        files.add(norm(path))
    return files


def strip_cmake_comments(text):
    out = []
    for line in text.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        cut = line.find("#")
        out.append(line if cut < 0 else line[:cut])
    return "\n".join(out)


def cmake_texts(project):
    """(directory, comment-free text) of every CMake file of the project."""
    res = []
    for rel in stub_scan.project_files(project, CMAKE_EXT):
        full = os.path.join(project, rel)
        try:
            with open(full, "rb") as f:
                text = f.read().decode("utf-8", "replace")
        except (IOError, OSError):
            continue
        res.append((os.path.dirname(full), strip_cmake_comments(text)))
    return res


def mentioned(rel_to_cmake, text):
    """True when the path is named in the CMake text as a whole path (not as the
    tail of a longer path)."""
    cand = re.escape(rel_to_cmake.replace("\\", "/"))
    pat = (r"(?:(?<![\w.\-/])|(?<=\}/)|(?<=\}))" + cand + r"(?![\w.\-])")
    return re.search(pat, text) is not None


def not_built_marker(project, rel):
    """(marked, reason) from the first lines of a source file."""
    try:
        with open(os.path.join(project, rel), "rb") as f:
            head = f.read(8192).decode("utf-8", "replace")
    except (IOError, OSError):
        return False, ""
    head = "\n".join(head.split("\n")[:HEAD_LINES])
    m = NOT_BUILT_RX.search(head)
    if not m:
        return False, ""
    return True, (m.group(1) or "").strip()


def build_report(project, config, mode, counts, not_built, allowed, unverified, warns,
                 cc_sha):
    L = []
    a = L.append
    a("# Registration check")
    a("")
    a("Generated by scripts/check_registration.py. Do not edit by hand.")
    a("")
    a("A source file that is in the project folder but not in the build is not compiled, so")
    a("the feature it holds is missing from the firmware. This check lists those files.")
    a("")
    a("- Project: `%s`" % project.replace("\\", "/"))
    a("- Build configuration: %s" % config)
    a("- Evidence: %s" % {"compile_commands": "compile_commands.json (the compiler's own list)",
                          "textual": "textual search of the CMake files (weaker evidence)",
                          "textual-glob": "textual search; the CMake files use file(GLOB)"}[mode])
    if cc_sha:
        a("- compile_commands.json SHA-256: `%s`" % cc_sha)
    a("- Source files in the project: %d" % counts["sources"])
    a("- Built: %d" % counts["built"])
    a("- Not built (blocking): %d" % len(not_built))
    a("- Marked not-built with a reason: %d" % len(allowed))
    a("- Unverified: %d" % len(unverified))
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
        for r in rows:
            a("| " + " | ".join(stub_scan.display(str(c)) for c in r) + " |")
        a("")

    table("Not built", [(f, t) for f, t in not_built], ("File", "Problem"))
    table("Marked not-built (reviewer: check each reason)", allowed, ("File", "Reason"))
    table("Unverified", [(f, "named in no CMake file; the CMake files use file(GLOB)")
                         for f in unverified], ("File", "Note"))
    table("Warnings", warns, ("Code", "Text"))
    return "\n".join(L) + "\n"


def main(argv=None):
    ap = argparse.ArgumentParser(description="Check that every source file is part of the build")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    ap.add_argument("--project")
    ap.add_argument("--config", default="debug")
    ap.add_argument("--compile-commands")
    ap.add_argument("--report")
    ap.add_argument("--phase", default="7")
    ap.add_argument("--no-journal", action="store_true")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    st = carry_in.read_state(out)
    _src, j_project = carry_in.run_paths(out)
    project = stub_scan.pick_dir(args.project, st.get("project"), j_project)
    if not project or not os.path.isdir(project):
        print("ERROR[REG_PROJECT_MISSING]: project folder not found (use --project)")
        print("RESULT=fail")
        return 2

    sources = stub_scan.project_files(project, SOURCE_EXT)
    warns = []
    cc_path = os.path.abspath(args.compile_commands
                              or os.path.join(project, args.config, "compile_commands.json"))
    built_set, cc_sha = None, None
    mode = "compile_commands"
    if os.path.isfile(cc_path):
        built_set = compiled_files(cc_path)
        if built_set is None:
            warns.append(("REG_COMPILE_COMMANDS_UNREADABLE",
                          "%s cannot be read; falling back to a textual search" % cc_path))
        else:
            with open(cc_path, "rb") as f:
                cc_sha = sha256_bytes(f.read())
    else:
        warns.append(("REG_NO_COMPILE_COMMANDS",
                      "no compile_commands.json at %s; falling back to a textual search of "
                      "the CMake files (build first, or check that the build writes it)"
                      % cc_path))

    texts, glob_used = [], False
    if built_set is None:
        texts = cmake_texts(project)
        glob_used = any(GLOB_RX.search(t) for _d, t in texts)
        mode = "textual-glob" if glob_used else "textual"
        if not texts:
            warns.append(("REG_NO_CMAKE_FILES", "no CMakeLists.txt or *.cmake file found in the "
                          "project"))
        if glob_used:
            warns.append(("REG_GLOB_USED", "the CMake files use file(GLOB ...): a file that is "
                          "not named cannot be judged and is reported as unverified"))

    not_built, allowed, unverified = [], [], []
    built = 0
    for rel in sources:
        full = os.path.join(project, rel)
        if built_set is not None:
            ok = norm(full) in built_set
        else:
            ok = any(mentioned(os.path.relpath(full, d).replace("\\", "/"), t)
                     or mentioned(rel, t) for d, t in texts)
        if ok:
            built += 1
            continue
        marked, reason = not_built_marker(project, rel)
        if marked and reason:
            allowed.append((rel, reason))
        elif marked:
            not_built.append((rel, "has a boardmig: not-built marker without reason=\"...\""))
        elif built_set is None and glob_used:
            unverified.append(rel)
        elif built_set is not None:
            not_built.append((rel, "exists in the project but is not in compile_commands.json "
                              "(register it in CMakeLists.txt, then rebuild)"))
        else:
            not_built.append((rel, "is not named in any CMake file of the project (register it "
                              "with mcux_add_source, then rebuild)"))
    extra = []
    if not sources:
        extra.append(("REG_NO_SOURCES", "no .c, .cpp or .S file found under %s" % project))
    for rel in unverified:
        warns.append(("REG_UNVERIFIED", rel))

    counts = {"sources": len(sources), "built": built}
    report_path = os.path.abspath(args.report or os.path.join(out, REPORT_NAME))
    report = build_report(project, args.config, mode, counts,
                          not_built + [("-", t) for _c, t in extra], allowed, unverified, warns,
                          cc_sha)
    stub_scan.write_atomic(report_path, report)
    report_sha = sha256_bytes(report.encode("ascii", "replace"))

    n_block = len(not_built) + len(extra)
    print("REG_PROJECT=%s" % project)
    print("REG_CONFIG=%s" % args.config)
    print("REG_MODE=%s" % mode)
    print("REG_SOURCE_FILES=%d" % len(sources))
    print("REG_BUILT=%d" % built)
    print("REG_NOT_BUILT=%d" % n_block)
    print("REG_ALLOWED=%d" % len(allowed))
    print("REG_UNVERIFIED=%d" % len(unverified))
    print("REG_REPORT=%s" % report_path)
    for code, text in extra:
        print("ERROR[%s]: %s" % (code, text))
    for rel, text in not_built:
        code = "REG_NOT_BUILT_NO_REASON" if "without reason" in text else "REG_NOT_BUILT"
        print("ERROR[%s]: %s: %s" % (code, rel, text))
    for rel, reason in allowed:
        print("ALLOWED[REG_NOT_BUILT]: %s: %s" % (rel, reason))
    for code, text in warns:
        print("WARN[%s]: %s" % (code, text))
    result = "fail" if n_block else "pass"
    print("RESULT=%s" % result)

    if not args.no_journal:
        try:
            import journal  # noqa
            jr = journal.Journal(out)
            if jr.exists():
                jr.append("registration.check", args.phase, {
                    "result": result, "blocking": n_block, "mode": mode,
                    "source_files": len(sources), "built": built, "allowed": len(allowed),
                    "unverified": len(unverified), "config": args.config,
                    "compile_commands_sha256": cc_sha,
                    "report": os.path.basename(report_path), "report_sha256": report_sha,
                    "project_hash": journal.tree_hash(project, skip_links=True),
                    "first_blocking": [{"file": r, "class": "REG_NOT_BUILT"}
                                       for r, _t in not_built[:50]]
                    + [{"file": "-", "class": c} for c, _t in extra],
                }, src="script")
        except Exception as e:  # never let bookkeeping break the check
            print("WARN: not journaled: %s" % e, file=sys.stderr)
    return 1 if n_block else 0


if __name__ == "__main__":
    sys.exit(main())
