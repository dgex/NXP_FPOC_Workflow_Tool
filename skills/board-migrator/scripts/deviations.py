#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - deviation records (output/deviations.md) and their approval
# =============================================================================
#
# Purpose: Read the deviation records that the agent writes when a guideline
#          rule must be broken, and work out which of them the user approved.
#          The warning gate (warning_gate.py) uses the approved records to waive
#          matching compiler warnings, and the journal (journal.py, guards >= 4)
#          refuses to complete a milestone while a record is not approved.
#
# Record format (output/deviations.md), one section per record:
#
#   ## D-001
#   - rule: Rule 11.5 (advisory)
#   - file: src/uart_port.c
#   - line: 42            (a line, or a range such as 40-45)
#   - flag: -Wcast-align  (optional: the compiler warning this record covers)
#   - rationale: why the rule must be broken here
#   - risk: what can go wrong, and why it is acceptable
#   - milestone: uart
#
# Required: rule, file, line, rationale, risk, milestone. A field may continue on
# the following indented lines. Other text in the file is ignored.
#
# Approval: the user approves a record at the milestone sign-off. The agent
# journals the answer as a decision:
#   journal.py decision --topic deviation:D-001 --question "record <hash>" \
#       --answer "<the user's answer, verbatim>"
# <hash> is the 12-character record hash printed by "deviations.py list". A
# record counts as approved only when the latest decision for its topic starts
# with an approving word (approve, approved, accept, yes, ok, confirmed) AND the
# question or answer quotes the CURRENT record hash. Editing a record after the
# approval therefore removes the approval (status "unbound").
#
# Statuses: approved, pending (no decision), rejected (not an approving answer),
#           unbound (approved, but the current record hash is not quoted).
#
# Standard library only. Python 3.8+.
#
# Usage:
#   python deviations.py [--out DIR] [--file FILE] list
#
# Output (KEY=VALUE, then lines, then RESULT):
#   DEV_FILE, DEV_COUNT, DEV_APPROVED, DEV_PENDING, DEV_REJECTED, DEV_UNBOUND
#   DEV[D-001]=<status> hash=<12 chars> <file>:<line> <rule>
#   ERROR[DEV_FORMAT]: line N: text       the file cannot be read as records
#   ERROR[DEV_NOT_APPROVED]: D-001 ...    a record that is not approved
#   RESULT=pass|fail                      pass when every record is approved
#
# Exit codes: 0 pass, 1 fail.
# =============================================================================

import argparse
import hashlib
import json
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
DEV_FILE = "deviations.md"
REQUIRED = ("rule", "file", "line", "rationale", "risk", "milestone")
HASH_LEN = 12
HEAD_RX = re.compile(r"^#{2,4}\s+(D-\d{3,})\b")
OTHER_HEAD_RX = re.compile(r"^#{1,6}\s")
FIELD_RX = re.compile(r"^\s*[-*]\s+([A-Za-z][A-Za-z _]*?)\s*:\s*(.*)$")
LINE_RX = re.compile(r"^(\d+)(?:\s*-\s*(\d+))?$")
APPROVE_RX = re.compile(r"^\s*(?:approved?|accepted?|yes|y|ok|okay|confirmed?)\b", re.I)


def norm_ws(text):
    return " ".join(str(text).split())


def norm_file(text):
    t = str(text).strip().strip("`").replace("\\", "/")
    while t.startswith("./"):
        t = t[2:]
    return t


def record_hash(rec):
    f = rec["fields"]
    data = {
        "id": rec["id"], "rule": norm_ws(f.get("rule", "")),
        "file": norm_file(f.get("file", "")).lower(), "line": norm_ws(f.get("line", "")),
        "flag": norm_ws(f.get("flag", "")), "rationale": norm_ws(f.get("rationale", "")),
        "risk": norm_ws(f.get("risk", "")), "milestone": norm_ws(f.get("milestone", "")),
    }
    text = json.dumps(data, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse(text):
    """Return (records, problems). problems is a list of (line, text)."""
    records, problems, seen = [], [], set()
    cur = None
    last = None

    def finish(rec):
        for key in REQUIRED:
            if not rec["fields"].get(key):
                problems.append((rec["heading_line"],
                                 "%s: missing field '%s'" % (rec["id"], key)))
                return
        m = LINE_RX.match(rec["fields"]["line"].strip())
        if not m:
            problems.append((rec["heading_line"], "%s: 'line' must be a number or a range "
                             "such as 40-45" % rec["id"]))
            return
        lo = int(m.group(1))
        hi = int(m.group(2)) if m.group(2) else lo
        if hi < lo:
            problems.append((rec["heading_line"], "%s: line range is reversed" % rec["id"]))
            return
        rec["file"] = norm_file(rec["fields"]["file"])
        rec["lines"] = (lo, hi)
        rec["flag"] = rec["fields"].get("flag", "").strip()
        rec["hash"] = record_hash(rec)
        records.append(rec)

    for n, raw in enumerate(text.replace("\r\n", "\n").replace("\r", "\n").split("\n"), 1):
        m = HEAD_RX.match(raw)
        if m:
            if cur is not None:
                finish(cur)
            did = m.group(1)
            cur = {"id": did, "heading_line": n, "fields": {}}
            last = None
            if did in seen:
                problems.append((n, "duplicate record id %s" % did))
                cur = None
            seen.add(did)
            continue
        if OTHER_HEAD_RX.match(raw):
            if cur is not None:
                finish(cur)
            cur = None
            last = None
            continue
        if cur is None:
            continue
        fm = FIELD_RX.match(raw)
        if fm:
            last = fm.group(1).strip().lower().replace(" ", "_")
            cur["fields"][last] = fm.group(2).strip()
        elif raw.strip() and raw[:1] in (" ", "\t") and last:
            cur["fields"][last] = (cur["fields"][last] + " " + raw.strip()).strip()
    if cur is not None:
        finish(cur)
    return records, sorted(problems)


def load(path):
    """(records, problems) of a deviations file; a missing file has none."""
    if not path or not os.path.isfile(path):
        return [], []
    try:
        with open(path, "rb") as f:
            text = f.read().decode("utf-8", "replace")
    except (IOError, OSError) as e:
        return [], [(0, "cannot read %s: %s" % (path, e))]
    return parse(text)


def status_of(rec, events):
    """approved, pending, rejected or unbound (see the header)."""
    topic = "deviation:" + rec["id"]
    last = None
    for ev in events:
        if ev.get("type") == "decision" and (ev.get("payload") or {}).get("topic") == topic:
            last = ev
    if last is None:
        return "pending"
    p = last["payload"]
    answer = str(p.get("answer") or "")
    if not APPROVE_RX.match(answer):
        return "rejected"
    quoted = "%s %s" % (p.get("question") or "", answer)
    if rec["hash"][:HASH_LEN] not in quoted:
        return "unbound"
    return "approved"


def approved_records(records, events):
    return [r for r in records if status_of(r, events) == "approved"]


def covers(rec, rel_file, line, flag):
    """True when the record waives a warning at rel_file:line (with an optional flag)."""
    want = norm_file(rel_file).lower()
    have = rec["file"].lower()
    if want != have and not want.endswith("/" + have):
        return False
    lo, hi = rec["lines"]
    if not lo <= int(line) <= hi:
        return False
    if rec["flag"] and rec["flag"] != (flag or ""):
        return False
    return True


def waiver_for(approved, rel_file, line, flag):
    for rec in approved:
        if covers(rec, rel_file, line, flag):
            return rec
    return None


def reasons(path, events):
    """Reasons a milestone may not complete: format problems and records that are
    not approved. Used by the journal gates."""
    records, problems = load(path)
    out = ["%s line %d: %s" % (DEV_FILE, ln, text) for ln, text in problems]
    for rec in records:
        st = status_of(rec, events)
        short = rec["hash"][:HASH_LEN]
        if st == "pending":
            out.append("deviation %s has no user approval (record the decision: journal.py "
                       "decision --topic deviation:%s --question \"record %s\" --answer "
                       "\"<verbatim>\")" % (rec["id"], rec["id"], short))
        elif st == "rejected":
            out.append("deviation %s was not approved: remove the deviating code, or ask the "
                       "user again" % rec["id"])
        elif st == "unbound":
            out.append("the approval of deviation %s does not quote the current record hash "
                       "%s (the record changed after the approval, or the hash was left out)"
                       % (rec["id"], short))
    return out


def load_events(out):
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import journal  # noqa
    j = journal.Journal(out)
    if not j.exists():
        return []
    events, _, _ = j.read()
    return events


def cmd_list(args):
    out = os.path.abspath(args.out)
    path = os.path.abspath(args.file or os.path.join(out, DEV_FILE))
    records, problems = load(path)
    try:
        events = load_events(out)
    except Exception:  # a damaged journal is reported by journal.py itself
        events = []
    counts = {"approved": 0, "pending": 0, "rejected": 0, "unbound": 0}
    lines = []
    for rec in records:
        st = status_of(rec, events)
        counts[st] += 1
        lines.append("DEV[%s]=%s hash=%s %s:%s %s" % (
            rec["id"], st, rec["hash"][:HASH_LEN], rec["file"], rec["fields"]["line"],
            norm_ws(rec["fields"]["rule"])))
    print("DEV_FILE=%s" % path)
    print("DEV_COUNT=%d" % len(records))
    for key in ("approved", "pending", "rejected", "unbound"):
        print("DEV_%s=%d" % (key.upper(), counts[key]))
    for ln in lines:
        print(ln)
    bad = False
    for ln, text in problems:
        bad = True
        print("ERROR[DEV_FORMAT]: line %d: %s" % (ln, text))
    for rec in records:
        if status_of(rec, events) != "approved":
            bad = True
            print("ERROR[DEV_NOT_APPROVED]: %s is %s" % (rec["id"], status_of(rec, events)))
    print("RESULT=%s" % ("fail" if bad else "pass"))
    return 1 if bad else 0


def main(argv=None):
    ap = argparse.ArgumentParser(description="Deviation records and their approval")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"))
    ap.add_argument("--file")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("list")
    p.set_defaults(fn=cmd_list)
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
