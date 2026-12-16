#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - fidelity report check (Phase 7.5, CRITICAL RULE 16)
# =============================================================================
#
# Purpose: Check ./output/fidelity_report.md against the approved manifest and
#          the journal, so that "every feature is delivered" is a result of a
#          script and not of the agent re-reading its own report. The check is
#          the same whoever wrote the report (the main agent, or a worker that
#          handoff.py gave the Phase 7.5 order to).
#
#          What it checks:
#            - the report has one table row per feature_inventory id of the
#              manifest, with the id in the id column (not only mentioned), and
#              no feature has two rows
#            - the columns: id, status, delivered, implementation, evidence
#              (found by the header row; without a header row the order is
#              id | status | delivered | implementation | evidence)
#            - the status is in_scope or capability_gap and equals the status of
#              the manifest; delivered is yes, no or n/a
#            - an in_scope feature is delivered (yes), names the implementing
#              file or symbol and gives the acceptance evidence; a file named in
#              the implementation cell must exist in the project
#            - a capability_gap feature has a matching capability_gaps entry with
#              a resolution in the manifest (the manifest is the plan that the
#              user approved: the approval is checked against the journal)
#            - with a journal (guards >= 4): the plan approval is still valid,
#              every deviation is approved, and the stub scan of the WHOLE
#              project, the warning gate and the registration check passed on
#              the CURRENT project tree (the same checks as phase.end 7.5)
#            - a warning when a feature is in no completed milestone
#
#          What it cannot check: that a long function really does what the
#          acceptance text says. The stub scan is a lexical check (see
#          stub_scan.py). The allowed empty hooks are printed so that the
#          reader can confirm none of them stands in for a feature.
#
# Usage:
#   python fidelity_check.py [--out DIR] [--report FILE] [--manifest FILE]
#                            [--project DIR] [--no-journal]
#
#   --out         run folder (default ./output or BOARDMIG_OUT)
#   --report      default <out>/fidelity_report.md
#   --manifest    default <out>/migration_manifest.json
#   --project     the new project (default: from the journal, run.init)
#   --no-journal  check the report and the manifest only; the plan approval and
#                 the quality gates are NOT checked (a warning says so)
#
# Stdout (KEY=VALUE, then findings, then RESULT):
#   FIDELITY_REPORT, FEATURES, IN_SCOPE, CAPABILITY_GAP, DELIVERED, ROWS,
#   STUB_ALLOWED_HOOKS, ERRORS, WARNINGS
#   ERROR[CODE]: text     WARN[CODE]: text     INFO[CODE]: text
#   RESULT=pass|fail
#
# Error codes: REPORT_MISSING, MANIFEST_UNREADABLE, REPORT_COLUMNS_MISSING,
#   FEATURE_NO_ROW, DUPLICATE_ROW, STATUS_INVALID,
#   STATUS_MISMATCH, DELIVERED_INVALID, NOT_DELIVERED, IMPL_EMPTY, EVIDENCE_EMPTY,
#   IMPL_FILE_MISSING, GAP_NOT_APPROVED, GAP_NO_RESOLUTION, NO_JOURNAL,
#   PLAN_GATE, DEVIATION, QUALITY_GATE, DRAFT_LEFT (a row still holds the
#   TO CONFIRM marker or a '?' that fidelity_draft.py writes: unreviewed draft).
# Warning codes: UNKNOWN_ROW, IMPL_NO_FILE, GAP_UNLINKED, GAP_REPORTED_DELIVERED,
#   GAP_EVIDENCE_EMPTY, FEATURE_NO_MILESTONE, JOURNAL_NOT_CHECKED.
#
# Exit codes: 0 pass, 1 at least one ERROR, 2 usage, 4 journal damaged.
#
# This script only reads. It writes nothing and journals nothing.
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

import journal  # noqa: E402
import stub_scan  # noqa: E402

REPORT_NAME = "fidelity_report.md"
MANIFEST_NAME = "migration_manifest.json"
STATUS_VALUES = ("in_scope", "capability_gap")
DELIVERED_YES = ("yes",)
DELIVERED_NO = ("no", "n/a")
COLUMNS = ("id", "status", "delivered", "implementation", "evidence")
# fidelity_draft.py writes this marker into every cell the reviewer still has to settle
DRAFT_MARK = "TO CONFIRM"
FILE_TOKEN = re.compile(r"[A-Za-z0-9_./\\-]+\.(?:c|h|cpp|cc|hpp|s)\b", re.IGNORECASE)
MAX_SHOWN = 15
SOURCE_EXTS = (".c", ".h", ".cpp", ".cc", ".hpp", ".s")


class Report(object):
    def __init__(self):
        self.keys = []
        self.items = []

    def key(self, name, value):
        self.keys.append((name, value))

    def error(self, code, msg):
        self.items.append(("ERROR", code, msg))

    def warn(self, code, msg):
        self.items.append(("WARN", code, msg))

    def info(self, code, msg):
        self.items.append(("INFO", code, msg))

    def count(self, level):
        return len([1 for lv, _c, _m in self.items if lv == level])


# ----------------------------------------------------------------------------
# report parsing
# ----------------------------------------------------------------------------
def clean(cell):
    return cell.strip().strip("`*_ ").strip()


def split_row(line):
    s = line.strip()
    if s.startswith("|"):
        s = s[1:]
    if s.endswith("|"):
        s = s[:-1]
    return [c.strip() for c in s.split("|")]


def is_separator(cells):
    return bool(cells) and all(re.match(r"^:?-{1,}:?$", c.replace(" ", "")) for c in cells if c != "")\
        and any(c != "" for c in cells)


def column_of(header):
    h = clean(header).lower()
    if h in ("id", "feature", "feature id", "feature_id"):
        return "id"
    if "status" in h:
        return "status"
    if "deliver" in h:
        return "delivered"
    if "implement" in h or "symbol" in h or h in ("file", "files", "file(s)", "code"):
        return "implementation"
    if "evidence" in h or "accept" in h or "proof" in h:
        return "evidence"
    return None


def parse_report(text):
    """Return (rows, problems). rows: list of dicts with the five columns (and 'line');
    problems: list of (code, text). A table needs a header row to name its columns; a
    table without one is read in the order of COLUMNS."""
    rows, problems = [], []
    colmap = None
    missing_reported = False
    for n, line in enumerate(text.splitlines(), 1):
        if not line.lstrip().startswith("|"):
            colmap = None if line.strip() == "" else colmap
            continue
        cells = split_row(line)
        if is_separator(cells):
            continue
        named = [column_of(c) for c in cells]
        if named.count("id") == 1 and any(x for x in named if x and x != "id"):
            colmap = {}
            for i, name in enumerate(named):
                if name and name not in colmap:
                    colmap[name] = i
            lack = [c for c in COLUMNS if c not in colmap]
            if lack and not missing_reported:
                problems.append(("REPORT_COLUMNS_MISSING",
                                 "the table header (line %d) has no column for: %s (needed: %s)"
                                 % (n, ", ".join(lack), ", ".join(COLUMNS))))
                missing_reported = True
            continue
        cmap = colmap if colmap is not None else dict((c, i) for i, c in enumerate(COLUMNS))
        row = {"line": n}
        for c in COLUMNS:
            i = cmap.get(c)
            row[c] = clean(cells[i]) if i is not None and i < len(cells) else ""
        if row["id"]:
            rows.append(row)
    return rows, problems


def norm_token(text):
    return re.sub(r"[\s-]+", "_", clean(text).lower())


# ----------------------------------------------------------------------------
# checks
# ----------------------------------------------------------------------------
def project_index(project):
    if not project or not os.path.isdir(project):
        return None, None
    rels = stub_scan.project_files(project, exts=SOURCE_EXTS)
    return set(r.lower() for r in rels), set(os.path.basename(r).lower() for r in rels)


def file_exists(token, full, base):
    t = token.replace("\\", "/").lstrip("./").lower()
    return t in full or os.path.basename(t) in base


def gap_entries(manifest):
    return [g for g in (manifest.get("capability_gaps") or []) if isinstance(g, dict)]


def check_gap(rep, fid, manifest, feats):
    gaps = gap_entries(manifest)
    linked = [g for g in gaps if isinstance(g.get("feature_ids"), list)]
    mine = [g for g in linked if fid in g["feature_ids"]]
    if mine:
        for g in mine:
            if not str(g.get("resolution", "")).strip():
                rep.error("GAP_NO_RESOLUTION", "feature '%s': its capability_gaps entry has no "
                          "resolution" % fid)
        return
    n_gap_feats = len([f for f in feats if f.get("status") == "capability_gap"])
    if linked:
        rep.error("GAP_NOT_APPROVED", "feature '%s' is a capability_gap but no capability_gaps "
                  "entry lists it in feature_ids" % fid)
    elif len(gaps) < n_gap_feats:
        rep.error("GAP_NOT_APPROVED", "feature '%s' is a capability_gap but the manifest has "
                  "only %d capability_gaps entries for %d such features" % (fid, len(gaps), n_gap_feats))
    else:
        for g in gaps:
            if not str(g.get("resolution", "")).strip():
                rep.error("GAP_NO_RESOLUTION", "a capability_gaps entry has no resolution")
        rep.warn("GAP_UNLINKED", "feature '%s': the capability_gaps entries carry no feature_ids, "
                 "so the gap cannot be tied to the feature by id" % fid)


def check_rows(rep, rows, feats, manifest, full, base):
    by_id = {}
    for r in rows:
        by_id.setdefault(r["id"], []).append(r)
    known = set(f.get("id") for f in feats if isinstance(f, dict))
    delivered_n = 0
    for f in feats:
        fid = f.get("id")
        mstatus = f.get("status")
        got = by_id.get(fid, [])
        if not got:
            rep.error("FEATURE_NO_ROW", "no table row has the feature '%s' in its id column" % fid)
            continue
        if len(got) > 1:
            rep.error("DUPLICATE_ROW", "feature '%s' has %d rows (lines %s); one row per feature"
                      % (fid, len(got), ", ".join(str(r["line"]) for r in got)))
        r = got[0]
        where = "line %d, feature '%s'" % (r["line"], fid)
        if DRAFT_MARK.lower() in " ".join(r[c] for c in COLUMNS).lower() \
                or clean(r["delivered"]) == "?":
            rep.error("DRAFT_LEFT", "%s: the row is still a draft (it holds '%s' or '?'); read the "
                      "code and fill in delivered, implementation and evidence" % (where, DRAFT_MARK))
            continue
        st = norm_token(r["status"])
        dv = clean(r["delivered"]).lower()
        if st not in STATUS_VALUES:
            rep.error("STATUS_INVALID", "%s: status '%s' is not one of %s"
                      % (where, r["status"], " | ".join(STATUS_VALUES)))
        elif st != mstatus:
            rep.error("STATUS_MISMATCH", "%s: the report says %s, the approved manifest says %s"
                      % (where, st, mstatus))
        if dv not in DELIVERED_YES + DELIVERED_NO:
            rep.error("DELIVERED_INVALID", "%s: delivered '%s' is not yes, no or n/a"
                      % (where, r["delivered"]))
            continue
        if mstatus == "in_scope":
            if dv not in DELIVERED_YES:
                rep.error("NOT_DELIVERED", "%s: an in_scope feature is not delivered (delivered=%s); "
                          "finish it or route it through the capability-gap gate, then reconcile "
                          "again (rule 16)" % (where, dv))
                continue
            delivered_n += 1
            if not r["implementation"]:
                rep.error("IMPL_EMPTY", "%s: no file or symbol that implements it" % where)
            else:
                toks = FILE_TOKEN.findall(r["implementation"])
                if not toks:
                    rep.warn("IMPL_NO_FILE", "%s: the implementation cell names no source file, so "
                             "it cannot be looked up" % where)
                elif full is not None:
                    for t in toks:
                        if not file_exists(t, full, base):
                            rep.error("IMPL_FILE_MISSING", "%s: '%s' is not a source file of the "
                                      "project" % (where, t))
            if not r["evidence"]:
                rep.error("EVIDENCE_EMPTY", "%s: no acceptance evidence (build or runtime)" % where)
        elif mstatus == "capability_gap":
            if dv in DELIVERED_YES:
                rep.warn("GAP_REPORTED_DELIVERED", "%s: a capability_gap feature is reported as "
                         "delivered; the manifest and the report disagree" % where)
            check_gap(rep, fid, manifest, feats)
            if not r["evidence"]:
                rep.warn("GAP_EVIDENCE_EMPTY", "%s: name the approved resolution in the evidence "
                         "cell" % where)
    for fid in sorted(i for i in by_id if i not in known):
        rep.warn("UNKNOWN_ROW", "row for '%s' (line %d) is not a feature of the manifest"
                 % (fid, by_id[fid][0]["line"]))
    return delivered_n


def check_journal(rep, out, project, feats):
    """Plan approval, deviations, quality gates, milestones. Return exit code or None."""
    j = journal.Journal(out)
    if not j.exists():
        rep.error("NO_JOURNAL", "no journal in %s: the plan approval and the stub scan cannot be "
                  "checked (use --no-journal only for a standalone look at the report)" % out)
        return None, project
    events, problems, torn = j.read()
    if problems or torn:
        print("ERROR: journal is damaged: %s" % "; ".join(problems or ["torn tail"]),
              file=sys.stderr)
        return 4, project
    project = project or journal.run_project(events)
    for r in journal.plan_reasons(events, out):
        rep.error("PLAN_GATE", r)
    for r in journal.deviation_reasons(events, out):
        rep.error("DEVIATION", r)
    for r in journal.quality_reasons(events, project, -1, "phase 7.5", full_scan=True):
        rep.error("QUALITY_GATE", r)
    if journal.run_flags(events)[0] < 4:
        rep.info("GUARDS_OLD", "this run uses guards < 4: the stub scan and the other quality "
                 "gates are not enforced by the journal")
    scan = journal.latest_script_event(events, "stub.scan", -1, "all")
    if scan is not None:
        rep.key("STUB_ALLOWED_HOOKS", scan["payload"].get("allowed", 0))
        if scan["payload"].get("allowed"):
            rep.info("ALLOWED_HOOKS", "%s allowed empty hook(s) are listed in stub_scan.md: confirm "
                     "none of them stands in for an in_scope feature" % scan["payload"].get("allowed"))
    ms = journal.milestones_of(events)
    done = set()
    listed = False
    for m in ms.values():
        if m.get("features"):
            listed = True
        if m.get("status") == "complete":
            done.update(m.get("features") or [])
    if listed:
        for f in feats:
            if f.get("status") == "in_scope" and f.get("id") not in done:
                rep.warn("FEATURE_NO_MILESTONE", "in_scope feature '%s' is in no completed milestone "
                         "(milestone start/complete --features)" % f.get("id"))
    else:
        rep.info("MILESTONES_NO_FEATURES", "no milestone lists its features, so the milestone log "
                 "cannot be matched to the feature ids")
    return None, project


# ----------------------------------------------------------------------------
# driver
# ----------------------------------------------------------------------------
def render(rep):
    print("FIDELITY_REPORT=%s" % rep.path.replace("\\", "/"))
    for k, v in rep.keys:
        print("%s=%s" % (k, v))
    print("ERRORS=%d" % rep.count("ERROR"))
    print("WARNINGS=%d" % rep.count("WARN"))
    shown = {}
    totals = {}
    for lv, cd, _m in rep.items:
        totals[(lv, cd)] = totals.get((lv, cd), 0) + 1
    for lv, cd, msg in rep.items:
        k = (lv, cd)
        shown[k] = shown.get(k, 0) + 1
        if shown[k] <= MAX_SHOWN:
            print("%s[%s]: %s" % (lv, cd, msg))
        elif shown[k] == MAX_SHOWN + 1:
            print("%s[%s]: ... and %d more" % (lv, cd, totals[k] - MAX_SHOWN))
    ok = rep.count("ERROR") == 0
    print("RESULT=%s" % ("pass" if ok else "fail"))
    return ok


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = argparse.ArgumentParser(description="Check fidelity_report.md (Phase 7.5)")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    ap.add_argument("--report")
    ap.add_argument("--manifest")
    ap.add_argument("--project")
    ap.add_argument("--no-journal", action="store_true")
    args = ap.parse_args(argv)

    out = os.path.abspath(args.out)
    rep = Report()
    rep.path = os.path.abspath(args.report or os.path.join(out, REPORT_NAME))
    mpath = os.path.abspath(args.manifest or os.path.join(out, MANIFEST_NAME))

    if not os.path.isfile(rep.path):
        rep.error("REPORT_MISSING", "%s not found" % rep.path)
        render(rep)
        return 1
    try:
        with open(mpath, "r", encoding="utf-8") as f:
            manifest = json.load(f)
        if not isinstance(manifest, dict):
            raise ValueError("not an object")
    except (IOError, OSError, ValueError) as e:
        rep.error("MANIFEST_UNREADABLE", "cannot read %s: %s" % (mpath, e))
        render(rep)
        return 1
    feats = [f for f in (manifest.get("feature_inventory") or []) if isinstance(f, dict)]
    rep.key("FEATURES", len(feats))
    rep.key("IN_SCOPE", len([f for f in feats if f.get("status") == "in_scope"]))
    rep.key("CAPABILITY_GAP", len([f for f in feats if f.get("status") == "capability_gap"]))

    with open(rep.path, "rb") as f:
        text = f.read().decode("utf-8", "replace")
    rows, problems = parse_report(text)
    rep.key("ROWS", len(rows))
    for code, msg in problems:
        rep.error(code, msg)

    project = os.path.abspath(args.project) if args.project else None
    code = None
    if args.no_journal:
        rep.warn("JOURNAL_NOT_CHECKED", "the plan approval, the deviations and the stub scan were "
                 "NOT checked (--no-journal)")
    else:
        code, project = check_journal(rep, out, project, feats)
        if code:
            return code
    full, base = project_index(project)
    if full is None:
        rep.warn("JOURNAL_NOT_CHECKED", "no project folder known: the files named in the "
                 "implementation cells were not looked up")
    delivered = check_rows(rep, rows, feats, manifest, full, base)
    rep.key("DELIVERED", delivered)
    ok = render(rep)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
