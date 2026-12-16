#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - fidelity report draft (Phase 7.5 helper, Step 7)
# =============================================================================
#
# Purpose: Do the clerical part of the Phase 7.5 reconciliation. The script
#          cross-references the feature_inventory ids of the approved manifest
#          with the milestones of the journal and with migration_log.md, and
#          writes a DRAFT of the report: one table row per feature with the
#          columns that fidelity_check.py reads (id | status | delivered |
#          implementation | evidence), plus review notes (acceptance text,
#          milestones, log sections, source files named in the log).
#
#          The draft is a work list, not a result:
#            - it is written to fidelity_report.draft.md and NEVER to
#              fidelity_report.md (the script refuses that name), because the
#              phase.end 7.5 row check accepts any row that names a feature id
#            - an in_scope row is never "delivered = yes": delivered is "?" and
#              the implementation and evidence cells start with "TO CONFIRM".
#              fidelity_check.py fails every row that still holds the marker
#              (DRAFT_LEFT), so an unreviewed draft cannot pass by accident
#            - what the script states as fact is limited to what the journal and
#              the log say (which milestone lists the feature, its build,
#              runtime and sign-off values, the files the log names that exist
#              in the project). Whether the code does what the acceptance text
#              says is judged by whoever turns the draft into the report
#            - a capability_gap row is complete when a capability_gaps entry of
#              the manifest lists the feature in feature_ids (the resolution is
#              copied); otherwise it is marked TO CONFIRM
#
#          Warnings (the draft is still written): a feature in no milestone, a
#          milestone that names an unknown feature id, a feature the log does
#          not mention, a log line that says "deferred" for an in_scope feature,
#          a file named in the log that is not in the project.
#
# Usage:
#   python fidelity_draft.py [--out DIR] [--manifest FILE] [--log FILE]
#                            [--project DIR] [--draft FILE] [--no-journal]
#
#   --out         run folder (default ./output or BOARDMIG_OUT)
#   --manifest    default <out>/migration_manifest.json
#   --log         default <out>/migration_log.md (a missing log is a warning)
#   --project     the new project (default: from the journal, run.init)
#   --draft       default <out>/fidelity_report.draft.md
#   --no-journal  do not read the journal (no milestone information)
#
# Stdout (KEY=VALUE, then findings, then RESULT):
#   FIDELITY_DRAFT, FEATURES, IN_SCOPE, CAPABILITY_GAP, WITH_MILESTONE, IN_LOG,
#   CANDIDATE_FILES, WARNINGS, NEXT
#   ERROR[CODE]: text     WARN[CODE]: text     INFO[CODE]: text
#   RESULT=draft_written|fail   (draft_written means the file was written, not
#                                that any feature is delivered)
#
# Error codes: MANIFEST_UNREADABLE, NO_FEATURES, DRAFT_NAME_REFUSED, WRITE_FAILED.
# Warning codes: LOG_MISSING, FEATURE_NO_MILESTONE, MILESTONE_NOT_COMPLETE,
#   MILESTONE_UNKNOWN_FEATURE, FEATURE_NOT_IN_LOG, LOG_DEFERRED, LOG_FILE_MISSING,
#   GAP_UNLINKED, NO_JOURNAL, PROJECT_UNKNOWN.
#
# Exit codes: 0 draft written, 1 error, 2 usage, 4 journal damaged.
#
# This script writes only the draft file. It journals nothing.
# Standard library only. Python 3.8+.
# =============================================================================

import argparse
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import fidelity_check  # noqa: E402
import journal  # noqa: E402

DRAFT_NAME = "fidelity_report.draft.md"
LOG_NAME = "migration_log.md"
DRAFT_MARK = fidelity_check.DRAFT_MARK
HEADING = re.compile(r"^\s{0,3}#{1,6}\s+(.*?)\s*#*\s*$")
MAX_SHOWN = 15
MAX_FILES_IN_CELL = 5


class Findings(object):
    def __init__(self):
        self.items = []

    def add(self, level, code, msg):
        self.items.append((level, code, msg))

    def count(self, level):
        return len([1 for lv, _c, _m in self.items if lv == level])


def cell(text):
    """One table cell: no pipe, no line break, no leading or trailing blanks."""
    return " ".join(str(text).replace("|", "/").split())


def token_re(fid):
    return re.compile(r"(?<![A-Za-z0-9_])" + re.escape(fid) + r"(?![A-Za-z0-9_])")


# ----------------------------------------------------------------------------
# the milestone log
# ----------------------------------------------------------------------------
def split_sections(text):
    """The log as a list of sections: {title, line, lines: [(line number, text)]}. Text before
    the first heading is a section with an empty title."""
    sections = [{"title": "", "line": 1, "lines": []}]
    for n, line in enumerate(text.splitlines(), 1):
        m = HEADING.match(line)
        if m:
            sections.append({"title": m.group(1).strip(), "line": n, "lines": []})
        else:
            sections[-1]["lines"].append((n, line))
    return [s for s in sections if s["title"] or any(t.strip() for _n, t in s["lines"])]


def sections_naming(sections, fid):
    rx = token_re(fid)
    res = []
    for s in sections:
        body = [t for _n, t in s["lines"]]
        if rx.search(s["title"]) or any(rx.search(t) for t in body):
            res.append(s)
    return res


def deferred_lines(section, fid):
    rx = token_re(fid)
    hits = []
    for n, t in section["lines"]:
        if rx.search(t) and re.search(r"\bdeferred\b", t, re.IGNORECASE):
            hits.append(n)
    return hits


def files_named(sections):
    """Source file tokens in the sections, in order of first appearance."""
    seen, res = set(), []
    for s in sections:
        texts = [s["title"]] + [t for _n, t in s["lines"]]
        for t in texts:
            for tok in fidelity_check.FILE_TOKEN.findall(t):
                key = tok.replace("\\", "/").lower()
                if key not in seen:
                    seen.add(key)
                    res.append(tok.replace("\\", "/"))
    return res


# ----------------------------------------------------------------------------
# the journal side
# ----------------------------------------------------------------------------
def milestone_info(events, feats, find):
    """name -> info for the milestones of the journal, and the milestones per feature id."""
    ms = journal.milestones_of(events)
    ordered = sorted(ms.items(), key=lambda kv: kv[1]["seq_start"])
    known = set(f.get("id") for f in feats)
    per_feature = {}
    listed = False
    for name, m in ordered:
        feats_of = list(m.get("features") or [])
        if feats_of:
            listed = True
        for fid in feats_of:
            per_feature.setdefault(fid, []).append((name, m))
            if fid not in known:
                find.add("WARN", "MILESTONE_UNKNOWN_FEATURE",
                         "milestone '%s' names '%s', which is not a feature_inventory id of the "
                         "manifest" % (name, fid))
    return per_feature, listed


def milestone_text(name, m):
    if m.get("status") == "complete":
        return "milestone %s complete (build %s, runtime %s, sign-off %s)" % (
            name, m.get("build") or "n/a", m.get("runtime") or "n/a", m.get("signoff") or "n/a")
    return "milestone %s in progress" % name


# ----------------------------------------------------------------------------
# the draft
# ----------------------------------------------------------------------------
def gap_resolution(manifest, fid):
    for g in fidelity_check.gap_entries(manifest):
        ids = g.get("feature_ids")
        if isinstance(ids, list) and fid in ids and str(g.get("resolution", "")).strip():
            return str(g["resolution"]).strip()
    return None


def build_draft(feats, manifest, per_feature, listed, sections, project_files, find):
    rows, notes = [], []
    with_ms = in_log = cand_total = 0
    for f in feats:
        fid = f.get("id")
        status = f.get("status")
        mine = per_feature.get(fid, [])
        done = [(n, m) for n, m in mine if m.get("status") == "complete"]
        named = sections_naming(sections, fid) if sections is not None else []
        all_files = files_named(named)
        exist, absent = [], []
        for tok in all_files:
            if project_files is None:
                exist.append(tok)
            elif fidelity_check.file_exists(tok, project_files[0], project_files[1]):
                exist.append(tok)
            else:
                absent.append(tok)
        if mine:
            with_ms += 1
        if named:
            in_log += 1
        cand_total += len(exist)

        if status == "in_scope":
            if listed and not mine:
                find.add("WARN", "FEATURE_NO_MILESTONE",
                         "in_scope feature '%s' is in no milestone of the journal "
                         "(milestone start --features)" % fid)
            elif listed and not done:
                find.add("WARN", "MILESTONE_NOT_COMPLETE",
                         "in_scope feature '%s' is only in milestones that are not complete" % fid)
            if sections is not None and not named:
                find.add("WARN", "FEATURE_NOT_IN_LOG",
                         "in_scope feature '%s' is not named in the milestone log" % fid)
            for s in named:
                for n in deferred_lines(s, fid):
                    find.add("WARN", "LOG_DEFERRED",
                             "line %d of the log says '%s' is deferred, but it is in_scope: a "
                             "deferral needs a capability-gap decision (rule 16)" % (n, fid))
            for tok in absent:
                find.add("WARN", "LOG_FILE_MISSING",
                         "the log names '%s' for '%s', which is not a source file of the project"
                         % (tok, fid))
            if exist:
                impl = "%s %s" % (DRAFT_MARK + ":", ", ".join(exist[:MAX_FILES_IN_CELL]))
                impl += " (named in the log; add the symbols)"
            else:
                impl = DRAFT_MARK + ": find the code that implements it"
            if done:
                ev = DRAFT_MARK + ": " + "; ".join(milestone_text(n, m) for n, m in done)
                ev += " (a lead, not proof of the acceptance text)"
            else:
                ev = DRAFT_MARK + ": no completed milestone lists this feature"
            rows.append((fid, status, "?", impl, ev))
        else:
            res = gap_resolution(manifest, fid)
            if res:
                rows.append((fid, status, "no", "n/a", "approved gap: %s" % res))
            else:
                find.add("WARN", "GAP_UNLINKED",
                         "capability_gap feature '%s' has no capability_gaps entry that lists it "
                         "in feature_ids with a resolution" % fid)
                rows.append((fid, status, "no", "n/a",
                             DRAFT_MARK + ": no capability_gaps entry with a resolution lists "
                             "this feature"))
        notes.append((f, mine, named, exist, absent))
    return rows, notes, with_ms, in_log, cand_total


def render_draft(rows, notes, have_log, have_journal):
    L = []
    L.append("# Fidelity report - DRAFT, NOT REVIEWED")
    L.append("")
    L.append("Written by fidelity_draft.py from migration_manifest.json%s%s. Nothing in the table "
             "is checked against the code." % (", the journal" if have_journal else "",
                                               " and migration_log.md" if have_log else ""))
    L.append("Every cell that says `%s` and every `?` is for the reviewer to settle: read the code, "
             "then write delivered (yes, no or n/a), the implementing file(s) and symbol(s), and the "
             "acceptance evidence (build or runtime)." % DRAFT_MARK)
    L.append("Save the result as fidelity_report.md (not this file) and run fidelity_check.py. It fails "
             "every row that still holds the marker.")
    L.append("")
    L.append("| id | status | delivered | implementation | evidence |")
    L.append("|---|---|---|---|---|")
    for r in rows:
        L.append("| " + " | ".join(cell(c) for c in r) + " |")
    L.append("")
    L.append("## Review notes (not part of the table)")
    for f, mine, named, exist, absent in notes:
        L.append("")
        L.append("### %s (%s)" % (cell(f.get("id")), cell(f.get("status"))))
        L.append("- Description: %s" % cell(f.get("description", "")))
        L.append("- Acceptance: %s" % cell(f.get("acceptance", "")))
        if mine:
            L.append("- Milestones: %s" % "; ".join(milestone_text(n, m) for n, m in mine))
        else:
            L.append("- Milestones: none lists this feature")
        if named:
            L.append("- Log sections: %s" % "; ".join(
                '"%s" (line %d)' % (cell(s["title"] or "start of the log"), s["line"]) for s in named))
        else:
            L.append("- Log sections: none names this feature")
        if exist:
            L.append("- Files named in the log (found in the project): %s" % ", ".join(exist))
        if absent:
            L.append("- Files named in the log (NOT in the project): %s" % ", ".join(absent))
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------
def emit(find, keys):
    for k, v in keys:
        print("%s=%s" % (k, v))
    print("WARNINGS=%d" % find.count("WARN"))
    shown, totals = {}, {}
    for lv, cd, _m in find.items:
        totals[(lv, cd)] = totals.get((lv, cd), 0) + 1
    for lv, cd, msg in find.items:
        k = (lv, cd)
        shown[k] = shown.get(k, 0) + 1
        if shown[k] <= MAX_SHOWN:
            print("%s[%s]: %s" % (lv, cd, msg))
        elif shown[k] == MAX_SHOWN + 1:
            print("%s[%s]: ... and %d more" % (lv, cd, totals[k] - MAX_SHOWN))


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Draft fidelity_report.md (Phase 7.5 helper)")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    ap.add_argument("--manifest")
    ap.add_argument("--log")
    ap.add_argument("--project")
    ap.add_argument("--draft")
    ap.add_argument("--no-journal", action="store_true")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    find = Findings()
    draft = os.path.abspath(args.draft or os.path.join(out, DRAFT_NAME))
    mpath = os.path.abspath(args.manifest or os.path.join(out, fidelity_check.MANIFEST_NAME))
    lpath = os.path.abspath(args.log or os.path.join(out, LOG_NAME))
    keys = [("FIDELITY_DRAFT", draft.replace("\\", "/"))]

    def fail(code, msg):
        find.add("ERROR", code, msg)
        emit(find, keys)
        print("RESULT=fail")
        return 1

    if os.path.basename(draft).lower() == fidelity_check.REPORT_NAME:
        return fail("DRAFT_NAME_REFUSED", "the draft must not be named %s: that file is the report "
                    "that phase.end 7.5 and fidelity_check.py read, and only a reviewed report may "
                    "carry that name" % fidelity_check.REPORT_NAME)
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        if not isinstance(manifest, dict):
            raise ValueError("not an object")
    except (IOError, OSError, ValueError) as e:
        return fail("MANIFEST_UNREADABLE", "cannot read %s: %s" % (mpath, e))
    feats = [f for f in (manifest.get("feature_inventory") or []) if isinstance(f, dict)]
    if not feats:
        return fail("NO_FEATURES", "the manifest has no feature_inventory")
    keys += [("FEATURES", len(feats)),
             ("IN_SCOPE", len([f for f in feats if f.get("status") == "in_scope"])),
             ("CAPABILITY_GAP", len([f for f in feats if f.get("status") == "capability_gap"]))]

    project = os.path.abspath(args.project) if args.project else None
    per_feature, listed, have_journal = {}, False, False
    if args.no_journal:
        find.add("INFO", "NO_JOURNAL", "the journal was not read (--no-journal): no milestone "
                 "information in the draft")
    else:
        j = journal.Journal(out)
        if not j.exists():
            find.add("WARN", "NO_JOURNAL", "no journal in %s: no milestone information in the draft"
                     % out)
        else:
            events, problems, torn = j.read()
            if problems or torn:
                print("ERROR: journal is damaged: %s" % "; ".join(problems or ["torn tail"]),
                      file=sys.stderr)
                return 4
            have_journal = True
            project = project or journal.run_project(events)
            per_feature, listed = milestone_info(events, feats, find)
            if not listed:
                find.add("INFO", "MILESTONES_NO_FEATURES", "no milestone lists its features, so the "
                         "milestone column of the draft is empty (milestone start --features)")

    sections = None
    if os.path.isfile(lpath):
        with open(lpath, "rb") as f:
            sections = split_sections(f.read().decode("utf-8", "replace"))
    else:
        find.add("WARN", "LOG_MISSING", "%s not found: no log information in the draft" % lpath)

    project_files = fidelity_check.project_index(project)
    if project_files[0] is None:
        project_files = None
        find.add("WARN", "PROJECT_UNKNOWN", "no project folder known: the files named in the log "
                 "were not looked up")

    rows, notes, with_ms, in_log, cand = build_draft(
        feats, manifest, per_feature, listed, sections, project_files, find)
    text = render_draft(rows, notes, sections is not None, have_journal)
    try:
        os.makedirs(os.path.dirname(draft), exist_ok=True)
        tmp = draft + ".tmp"
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, draft)
    except (IOError, OSError) as e:
        return fail("WRITE_FAILED", "cannot write %s: %s" % (draft, e))
    keys += [("WITH_MILESTONE", with_ms), ("IN_LOG", in_log), ("CANDIDATE_FILES", cand),
             ("NEXT", "review every row, save as fidelity_report.md, run fidelity_check.py")]
    emit(find, keys)
    print("RESULT=draft_written")
    return 0


if __name__ == "__main__":
    sys.exit(main())
