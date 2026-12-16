#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - hand-off contract between the main agent and a worker
# =============================================================================
#
# Purpose: Let the main agent give a bounded piece of read-mostly work to a
#          worker (a fresh-context subagent, or the main agent itself working
#          inline) and take the result back ONLY after a script has checked it.
#          The main agent keeps every user question, decision, approval and
#          phase or milestone event. A worker's own "I passed" is never trusted:
#          verify recomputes the hashes, compares the files on disk with a
#          snapshot taken when the order was made, audits the journal events
#          written meanwhile, and runs the phase artifact checks.
#
# Usage:
#   python handoff.py --out DIR create --worker NAME --phase P --task TEXT
#                     [--mode subagent|inline] [--input PATH ...] [--allow GLOB ...]
#                     [--expect PATH ...] [--forbid TEXT ...] [--decision TOPIC ...]
#                     [--minutes N] [--artifact-gate] [--check fidelity_check ...]
#                     [--supersedes H-001]
#   python handoff.py --out DIR create --preset fidelity [--mode subagent|inline]
#                     (the Phase 7.5 fidelity verifier: worker, phase, task, inputs,
#                     write scope, expected output and both checks are filled in;
#                     see references/handoff.md section 10)
#   python handoff.py --out DIR prompt --id H-001      (the text to give the worker)
#   python handoff.py --out DIR verify --id H-001      (accept or reject the result)
#   python handoff.py --out DIR abandon --id H-001 --reason TEXT
#   python handoff.py --out DIR status [--id H-001]
#
#   Files: output/handoffs/H-001/work_order.json   (work_order.schema.json)
#          output/handoffs/H-001/prompt.md
#          output/handoffs/H-001/result.json       (written by the worker,
#                                                   handoff_result.schema.json)
#          output/.boardmig/handoffs/H-001.snapshot.json
#   Paths are relative to output/. A path in the project is written relative to
#   output/ when the project is inside it (the normal case); '@project/<path>'
#   is only for a project outside output/.
#
# Journal: handoff.open / handoff.close events are written by this script only
#          (src=script). While a hand-off is open, journal.py refuses phase.end
#          of that phase (and milestone complete in phase 7).
#
# Stdout: KEY=VALUE lines (HANDOFF_ID, HANDOFF_VERIFY, VIOLATION[n], FINDING[n],
#         QUESTION[topic], RESULT=pass|fail).
#
# Exit codes:
#   0  done / accepted      1  refused or rejected     2  usage error
#   3  journal or validator missing (jsonschema)       4  journal damaged
#   5  a worker actor tried a main-agent command
#   8  verified: the worker needs a user decision      9  verified: the worker is blocked
#
# Trust model: like journal.py this is an audit and guard aid for an honest
# agent, not a security boundary. It catches mistakes and forgotten flags; a
# worker that is set on cheating can still write any file.
# =============================================================================

import argparse
import calendar
import json
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
SKILL_DIR = os.path.dirname(HERE)
NAME_RE = re.compile(r"^[a-z][a-z0-9_-]{1,30}$")
ID_RE = re.compile(r"^H-[0-9]{3,}$")
DELEGABLE = ("1", "2", "3", "6", "7", "7.5")
SKIP_DIRS = (".boardmig", ".git", "__pycache__", ".vscode", ".idea")
# Journal events a main agent writes. While a hand-off is open they must come from the
# worker actor (inline mode) or not at all (subagent mode); anything else is reported.
PRIVILEGED_TYPES = (
    "decision", "assumption", "gate.approve", "gate.reject", "milestone.start",
    "milestone.complete", "phase.start", "phase.end", "phase.skip", "flash.done",
    "flash.skipped",
)
DEFAULT_FORBIDDEN = (
    "ask the user anything (return status needs_decision with open_questions instead)",
    "record decisions, assumptions, approvals, phase events or milestone events in the journal",
    "edit, delete or hand-write anything under .boardmig/",
    "edit a protected path (preserved files, files bound to the plan approval, this order)",
    "write any file outside allowed_write_paths",
    "flash, erase or reset a device",
    "run git commands that change history, push, or publish",
    "state a hash or a pass result you did not compute: the main agent re-checks everything",
)
MAX_SHOWN = 15
MAX_VIOLATIONS_STORED = 20
CHECKS = ("fidelity_check",)
# The Phase 7.5 fidelity verifier (Step 6c). The task text is the whole job description of
# a worker with no chat history; the order adds the inputs, the write scope and the checks.
FIDELITY_WORKER = "fidelity_verifier"
FIDELITY_TASK = (
    "Reconcile the delivered project against the approved feature_inventory (Phase 7.5, rule 16) "
    "as an independent reviewer who did not write the code. Read migration_manifest.json (the "
    "approved plan), migration_log.md and the project sources. You may start from "
    "fidelity_draft.py of the skill: it writes fidelity_report.draft.md, a list of leads that is "
    "NOT a result (every cell it could not confirm says TO CONFIRM). For EACH feature_inventory id: "
    "find the code that implements it (search for the APIs and symbols of its acceptance text), "
    "check that it does what the acceptance text says at full scope, and write one table row in "
    "fidelity_report.md with the columns id | status | delivered | implementation | evidence "
    "(status is in_scope or capability_gap as in the manifest; delivered is yes, no or n/a; "
    "implementation names the file(s) and symbol(s); evidence is the build or runtime proof). "
    "Run stub_scan.py (whole project, --phase 7.5), warning_gate.py and check_registration.py "
    "of the skill, and read the allowed empty hooks in stub_scan.md: none may stand in for an "
    "in_scope feature. A capability_gap feature needs a matching capability_gaps entry in the "
    "manifest. Never write delivered=yes for a stub, a hard-coded value or a reduced behavior. "
    "Then run fidelity_check.py of the skill on your report. If every in_scope feature is "
    "delivered and the check passes, return status done. If a feature is not delivered, still "
    "write the report (delivered=no), and return status blocked with one error finding per such "
    "feature (id = the feature id): the main agent decides what to do. Never edit a project file."
)
FIDELITY_ALLOW = ("fidelity_report.md", "fidelity_report.draft.md", "stub_scan.md",
                  "warning_gate.md", "registration_check.md")
FIDELITY_INPUTS = ("migration_manifest.json", "layer_map.json", "migration_log.md")
FIDELITY_FORBID = (
    "edit, create or delete any file of the project (the verifier reads the project; fixing it "
    "is the main agent's job)",
)


def journal_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import journal  # noqa
    return journal


def validate_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import validate_artifact  # noqa
    return validate_artifact


def carry_module():
    if HERE not in sys.path:
        sys.path.insert(0, HERE)
    import carry_in  # noqa
    return carry_in


# ----------------------------------------------------------------------------
# helpers
# ----------------------------------------------------------------------------
def norm(p):
    p = str(p).replace("\\", "/").strip()
    while p.startswith("./"):
        p = p[2:]
    return p


def project_dir_of(events, jm):
    return (jm.run_paths(events) or {}).get("project_dir")


def project_rel_of(out, project):
    """The project folder relative to out, or None when it is outside out (or unset)."""
    if not project:
        return None
    try:
        rel = os.path.relpath(os.path.abspath(project), os.path.abspath(out))
    except ValueError:
        return None
    if rel.startswith("..") or os.path.isabs(rel):
        return None
    return rel.replace("\\", "/")


def resolve_pattern(pat, proj_rel):
    p = norm(pat)
    if p == "@project" or p.startswith("@project/"):
        rest = p[len("@project"):].lstrip("/")
        if proj_rel is not None:
            return (proj_rel + "/" + rest) if rest else proj_rel + "/**"
    return p


def abs_of(out, project, rel):
    p = norm(rel)
    if p == "@project" or p.startswith("@project/"):
        return os.path.join(project or "", *p[len("@project"):].lstrip("/").split("/"))
    if os.path.isabs(p):
        return p
    return os.path.join(out, *p.split("/"))


def rel_of(out, project, path):
    """Store a user supplied path as relative to out when it is inside out."""
    p = norm(path)
    if p.startswith("@project"):
        return p
    ap = os.path.abspath(p if os.path.isabs(p) else os.path.join(out, p))
    r = project_rel_of(out, ap)
    if r is not None:
        return r
    return ap.replace("\\", "/")


def matches(patterns, rel, proj_rel):
    va = validate_module()
    for pat in patterns:
        if va.glob_regex(resolve_pattern(pat, proj_rel)).match(norm(rel)):
            return True
    return False


def walk_files(base, jm, prefix=""):
    res = {}
    if not base or not os.path.isdir(base):
        return res
    for root, dirs, files in os.walk(base):
        dirs[:] = sorted(
            d for d in dirs
            if d not in SKIP_DIRS and d not in jm.LINK_DIR_NAMES
            and not jm.is_link(os.path.join(root, d))
            and not os.path.exists(os.path.join(root, d, "CMakeCache.txt"))
            and not os.path.exists(os.path.join(root, d, "build.ninja"))
        )
        for fn in sorted(files):
            fp = os.path.join(root, fn)
            h = jm.sha256_file(fp)
            if h:
                res[prefix + os.path.relpath(fp, base).replace("\\", "/")] = h
    return res


def snapshot(out, project, proj_rel, jm):
    snap = walk_files(out, jm)
    if project and proj_rel is None:
        snap.update(walk_files(project, jm, prefix="@project/"))
    return snap


def diff_snapshots(before, after):
    changes = []
    for rel, h in after.items():
        if rel not in before:
            changes.append(("added", rel))
        elif before[rel] != h:
            changes.append(("modified", rel))
    for rel in before:
        if rel not in after:
            changes.append(("removed", rel))
    return sorted(changes, key=lambda c: c[1])


def input_hash(out, project, jm, rel):
    ap = abs_of(out, project, rel)
    if os.path.isdir(ap):
        return jm.sha256_bytes(jm.canonical(sorted(walk_files(ap, jm).items())).encode("ascii"))
    return jm.sha256_file(ap)


def run_validator(kind, path, extra=()):
    """Return a list of ERROR lines (empty = pass); a validator that cannot run is an error."""
    cmd = [sys.executable, os.path.join(HERE, "validate_artifact.py"), kind, path] + list(extra)
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except Exception as e:  # timeout, OS error
        return ["could not run validate_artifact.py: %s" % e]
    text = p.stdout.decode("utf-8", "replace")
    if p.returncode == 0:
        return []
    if p.returncode == 3:
        notes = [l.strip() for l in text.splitlines()
                 if l.startswith(("JSONSCHEMA=", "HINT=", "SCHEMA_NOT_FOUND="))]
        return ["the artifact validator could not run (%s)" % ("; ".join(notes) or "exit 3")]
    errs = [l.strip() for l in text.splitlines() if l.startswith("ERROR[")]
    return errs or ["validate_artifact.py exit %d" % p.returncode]


def run_fidelity_check(out, project):
    """Run fidelity_check.py; return (error lines, warning lines, exit code)."""
    cmd = [sys.executable, os.path.join(HERE, "fidelity_check.py"), "--out", out]
    if project:
        cmd += ["--project", project]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=300)
    except Exception as e:  # timeout, OS error
        return ["could not run fidelity_check.py: %s" % e], [], 1
    text = p.stdout.decode("utf-8", "replace")
    errs = [l.strip() for l in text.splitlines() if l.startswith("ERROR[")]
    warns = [l.strip() for l in text.splitlines() if l.startswith("WARN[")]
    if p.returncode == 0:
        return [], warns, 0
    return errs or ["fidelity_check.py exit %d" % p.returncode], warns, p.returncode


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        json.dump(data, f, indent=2, sort_keys=True)
        f.write("\n")


def read_json(path):
    with open(path, "r", encoding="utf-8") as f:
        return json.load(f)


def need_journal(args, jm):
    j = jm.Journal(args.out, actor="main")
    if not j.exists():
        print("JOURNAL=missing")
        print("ERROR: no journal at %s. Run 'journal.py init' first." % j.path, file=sys.stderr)
        sys.exit(3)
    return j


def refuse_unless_main(args):
    if args.actor != "main":
        print("ACTOR=%s" % args.actor)
        print("REFUSED: '%s' is reserved for the main agent (a worker returns its result in "
              "result.json and stops)" % args.cmd)
        sys.exit(5)


def refuse(reasons, code=1):
    for r in reasons:
        print("  - " + r)
    print("RESULT=fail")
    return code


def damaged(events_problems_torn):
    events, problems, torn = events_problems_torn
    if problems or torn:
        print("ERROR: journal is damaged: %s" % "; ".join(problems or ["torn tail"]),
              file=sys.stderr)
        return True
    return False


# ----------------------------------------------------------------------------
# prompt
# ----------------------------------------------------------------------------
def build_prompt(order, out):
    hid, name, phase = order["id"], order["worker"], order["phase"]
    actor = order["journal_actor"]
    jpy = os.path.join(SKILL_DIR, "scripts", "journal.py")
    base = os.path.join(out, "handoffs", hid)
    L = []
    inline = order["mode"] == "inline"
    if inline:
        L.append("=== BEGIN WORKER BLOCK %s (inline) ===" % hid)
    L.append("# Work order %s - worker %s - phase %s" % (hid, name, phase))
    L.append("")
    if inline:
        L.append("You are running this order yourself, inside this block. Treat the block as a")
        L.append("separate job: use only what is listed below, obey every limit, and use the")
        L.append("worker actor for every journal call. The limits and the checks are the same as")
        L.append("for a fresh-context worker; what you lose is the fresh context (no independent")
        L.append("view), so say so in the summary of the result.")
    else:
        L.append("You are a worker with a fresh context. You have no chat history; everything")
        L.append("you need is on disk. You never talk to the user.")
    L.append("")
    L.append("1. Read the contract: %s" % os.path.join(base, "work_order.json").replace("\\", "/"))
    L.append("   It lists your task, the input files (with hashes), allowed_write_paths,")
    L.append("   protected_paths, forbidden_actions and expected_outputs. Its schema:")
    L.append("   %s" % os.path.join(SKILL_DIR, "references", "work_order.schema.json").replace("\\", "/"))
    L.append("2. Journal calls: set BOARDMIG_ACTOR=%s and/or pass --actor %s, for example" % (actor, actor))
    L.append('   python "%s" --out "%s" --actor %s brief --phase %s' % (
        jpy.replace("\\", "/"), out.replace("\\", "/"), actor, phase))
    L.append("   You may read the journal, run the checks, and emit note/error/artifact.write")
    L.append("   events. Every other journal command is refused for your actor.")
    L.append("3. Read the phase file named by that brief and critical_rules.md of the skill. Rule 15")
    L.append("   still applies: an NXP hardware fact is confirmed through chipdocs, or reported as")
    L.append("   not confirmed in findings. Rule 16 applies: never accept a stub as a delivered feature.")
    L.append("4. Do the task. Write only inside allowed_write_paths. A question for the user is")
    L.append("   never asked: return status needs_decision with the question and its options.")
    L.append("5. Write the result as JSON to %s" % os.path.join(base, "result.json").replace("\\", "/"))
    L.append("   (schema: %s)." % os.path.join(SKILL_DIR, "references", "handoff_result.schema.json").replace("\\", "/"))
    L.append("   status is done, blocked or needs_decision. List every file you wrote in outputs with")
    L.append("   its SHA-256 (the main agent recomputes it), your findings, and the evidence behind them.")
    L.append("6. Finish with one short line naming the result file. Do not paste the findings back:")
    L.append("   the main agent reads result.json after 'handoff.py verify'.")
    L.append("")
    L.append("Task: %s" % order["task"])
    L.append("")
    L.append("Time budget: %d minutes." % order["time_budget_minutes"])
    if inline:
        L.append("")
        L.append("When you reach the end of this block, stop acting as the worker, and run")
        L.append('  python "%s" --out "%s" verify --id %s' % (
            os.path.join(HERE, "handoff.py").replace("\\", "/"), out.replace("\\", "/"), hid))
        L.append("=== END WORKER BLOCK %s ===" % hid)
    return "\n".join(L) + "\n"


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------
def apply_preset(args):
    """Fill the arguments of a preset order. Returns a list of problems."""
    if not args.preset:
        return []
    problems = []
    if args.phase not in (None, "7.5"):
        problems.append("--preset fidelity belongs to phase 7.5, not phase %s" % args.phase)
    args.phase = "7.5"
    args.worker = args.worker or FIDELITY_WORKER
    args.task = args.task or FIDELITY_TASK
    args.allow = list(args.allow or []) + [a for a in FIDELITY_ALLOW
                                           if a not in (args.allow or [])]
    args.expect = list(args.expect or [])
    if "fidelity_report.md" not in args.expect:
        args.expect.append("fidelity_report.md")
    args.forbid = list(args.forbid or []) + list(FIDELITY_FORBID)
    args.artifact_gate = True
    args.check = list(args.check or [])
    if "fidelity_check" not in args.check:
        args.check.append("fidelity_check")
    return problems


def cmd_create(args):
    refuse_unless_main(args)
    jm = journal_module()
    va = validate_module()
    j = need_journal(args, jm)
    out = j.out
    problems = apply_preset(args)
    if not args.worker:
        problems.append("--worker is required (or --preset fidelity)")
    if not args.phase:
        problems.append("--phase is required (or --preset fidelity)")
    if not NAME_RE.match(args.worker or ""):
        problems.append("--worker must be a short lower-case name such as fidelity_verifier")
    if args.phase not in DELEGABLE:
        problems.append("phase %s stays with the main agent (delegable phases: %s)"
                        % (args.phase, ", ".join(DELEGABLE)))
    if not args.task or len(args.task.strip()) < 10:
        problems.append("--task needs a description of at least 10 characters")
    for field, vals in (("--allow", args.allow), ("--expect", args.expect)):
        for v in vals or []:
            why = va.bad_scope_path(v)
            if why and not norm(v).startswith("@project"):
                problems.append("%s '%s' is %s" % (field, v, why))
    if problems:
        return refuse(problems, 2)

    with j.locked():
        loaded = j.read()
        if damaged(loaded):
            return 4
        events = loaded[0]
        if not any(e["type"] == "run.init" for e in events):
            return refuse(["no run.init event: run 'journal.py init' first"], 1)
        reasons = []
        if jm.phase_marker(events, args.phase) != "start":
            reasons.append("phase %s is not in progress (record phase.start first)" % args.phase)
        hs = jm.handoffs_of(events)
        for hid0, h0 in sorted(hs.items()):
            if h0["status"] == "open":
                reasons.append("hand-off %s is still open; verify or abandon it first (one at "
                               "a time)" % hid0)
        hid = "H-%03d" % (len(hs) + 1)
        answered = []
        if args.supersedes:
            prev = hs.get(args.supersedes)
            if not prev:
                reasons.append("--supersedes %s: no such hand-off" % args.supersedes)
            elif prev["status"] != "needs_decision":
                reasons.append("--supersedes %s: that hand-off ended as '%s', not needs_decision"
                               % (args.supersedes, prev["status"]))
            else:
                close = events[prev["seq_close"] - 1]
                for q in close["payload"].get("questions") or []:
                    dec = [e for e in events if e["type"] == "decision"
                           and e["seq"] > prev["seq_close"]
                           and e["payload"].get("topic") == q.get("topic")]
                    if not dec:
                        reasons.append("question '%s' of %s has no recorded decision yet (ask "
                                       "the user, then journal.py decision --topic %s ...)"
                                       % (q.get("topic"), args.supersedes, q.get("topic")))
                    else:
                        answered.append((q.get("topic"), dec[-1]["payload"].get("answer")))
        if reasons:
            return refuse(reasons, 1)

        project = project_dir_of(events, jm)
        proj_rel = project_rel_of(out, project)
        # inputs
        input_args = list(args.input or [])
        if args.preset == "fidelity":
            for p in FIDELITY_INPUTS:
                if os.path.exists(os.path.join(out, p)) and p not in input_args:
                    input_args.append(p)
            if project and os.path.isdir(project):
                pin = proj_rel if proj_rel is not None else "@project"
                if pin not in input_args:
                    input_args.append(pin)
        inputs = []
        seen_inputs = set()
        for p in input_args:
            rel = rel_of(out, project, p)
            if rel in seen_inputs:
                continue
            seen_inputs.add(rel)
            h = input_hash(out, project, jm, rel)
            if h is None:
                return refuse(["input not found: %s" % p], 1)
            inputs.append({"path": rel, "sha256": h})
        # decisions the worker needs (it has no chat history)
        latest = {}
        for e in events:
            if e["type"] == "decision":
                latest[e["payload"].get("topic")] = e["payload"].get("answer")
        ctx = []
        seen_topics = set()
        for t in list(args.decision or []):
            if t not in latest:
                return refuse(["--decision %s: no such decision in the journal" % t], 1)
            ctx.append({"topic": t, "answer": str(latest[t])})
            seen_topics.add(t)
        for t, a in answered:
            if t not in seen_topics:
                ctx.append({"topic": t, "answer": str(a)})
        # scope
        result_path = "handoffs/%s/result.json" % hid
        expect = [rel_of(out, project, p) for p in (args.expect or [])]
        allowed = sorted(set([result_path] + [norm(a) for a in (args.allow or [])] + expect))
        protected = {"handoffs/%s/work_order.json" % hid, "handoffs/%s/prompt.md" % hid}
        approval = None
        for e in events:
            if e["type"] == "gate.approve" and e["payload"].get("gate") == "plan":
                approval = e
        if approval:
            for rel in (approval["payload"].get("artifacts") or {}):
                protected.add(norm(rel) if not os.path.isabs(rel) else rel_of(out, project, rel))
        try:
            carried = carry_module().read_state(out).get("files") or {}
        except Exception:
            carried = {}
        for _, entry in sorted(carried.items()):
            dst = norm(entry.get("dst", ""))
            if dst:
                protected.add((proj_rel + "/" + dst) if proj_rel is not None
                              else "@project/" + dst)
        for e in expect:
            if matches(sorted(protected), e, proj_rel):
                return refuse(["expected output '%s' is a protected path" % e], 1)
        order = {
            "schema_version": "1.0", "id": hid, "worker": args.worker, "phase": args.phase,
            "mode": args.mode, "task": args.task.strip(),
            "inputs": inputs, "allowed_write_paths": allowed,
            "protected_paths": sorted(protected),
            "forbidden_actions": list(DEFAULT_FORBIDDEN) + [f for f in (args.forbid or []) if f],
            "expected_outputs": expect, "result_path": result_path,
            "time_budget_minutes": args.minutes, "questions_allowed": False,
            "journal_actor": "worker:%s" % args.worker, "artifact_gate": bool(args.artifact_gate),
            "created_at": jm.utc_now(),
        }
        if args.check:
            order["verify_checks"] = sorted(set(args.check))
        if ctx:
            order["context_decisions"] = ctx
        if args.supersedes:
            order["supersedes"] = args.supersedes
        hdir = os.path.join(out, "handoffs", hid)
        order_path = os.path.join(hdir, "work_order.json")
        write_json(order_path, order)
        errs = run_validator("work_order", order_path)
        if errs:
            os.remove(order_path)
            return refuse(["work order is not valid: " + e for e in errs[:MAX_SHOWN]],
                          3 if any("could not run" in e for e in errs) else 1)
        prompt_path = os.path.join(hdir, "prompt.md")
        with open(prompt_path, "w", encoding="utf-8", newline="\n") as f:
            f.write(build_prompt(order, out))
        # the snapshot is taken last: the order and the prompt are part of it
        snap = snapshot(out, project, proj_rel, jm)
        snap_path = os.path.join(out, ".boardmig", "handoffs", hid + ".snapshot.json")
        write_json(snap_path, {"id": hid, "files": snap})
        payload = {
            "id": hid, "worker": args.worker, "mode": args.mode,
            "work_order": "handoffs/%s/work_order.json" % hid,
            "work_order_sha256": jm.sha256_file(order_path),
            "snapshot": ".boardmig/handoffs/%s.snapshot.json" % hid,
            "snapshot_sha256": jm.sha256_file(snap_path), "snapshot_files": len(snap),
            "supersedes": args.supersedes,
        }
        ev = j.append("handoff.open", args.phase, payload, src="script")
    print("HANDOFF_ID=%s" % hid)
    print("HANDOFF_WORKER=%s" % args.worker)
    print("HANDOFF_PHASE=%s" % args.phase)
    print("HANDOFF_MODE=%s" % args.mode)
    print("WORK_ORDER=%s" % order_path.replace("\\", "/"))
    print("PROMPT=%s" % prompt_path.replace("\\", "/"))
    print("RESULT_PATH=%s" % os.path.join(out, result_path).replace("\\", "/"))
    print("JOURNAL_ACTOR=%s" % order["journal_actor"])
    print("SNAPSHOT_FILES=%d" % len(snap))
    print("EVENT_SEQ=%d" % ev["seq"])
    print("RESULT=pass")
    return 0


def cmd_prompt(args):
    jm = journal_module()
    j = need_journal(args, jm)
    path = os.path.join(j.out, "handoffs", args.id, "prompt.md")
    if not os.path.isfile(path):
        print("ERROR: no prompt for %s" % args.id, file=sys.stderr)
        return 1
    with open(path, "r", encoding="utf-8") as f:
        sys.stdout.write(f.read())
    return 0


def cmd_verify(args):
    refuse_unless_main(args)
    jm = journal_module()
    j = need_journal(args, jm)
    out = j.out
    loaded = j.read()
    if damaged(loaded):
        return 4
    events = loaded[0]
    hs = jm.handoffs_of(events)
    h = hs.get(args.id)
    if not h:
        return refuse(["no hand-off %s" % args.id], 1)
    if h["status"] != "open":
        return refuse(["hand-off %s is already closed (%s)" % (args.id, h["status"])], 1)
    open_ev = events[h["seq_open"] - 1]
    op = open_ev["payload"]
    phase = open_ev.get("phase")
    project = project_dir_of(events, jm)
    proj_rel = project_rel_of(out, project)
    hdir = os.path.join(out, "handoffs", args.id)
    order_path = os.path.join(hdir, "work_order.json")
    violations, warnings = [], []
    order = None

    # 1. the order and the snapshot are the ones that were journaled
    if jm.sha256_file(order_path) != op.get("work_order_sha256"):
        violations.append("work_order.json is missing or was changed after the hand-off opened")
    else:
        order = read_json(order_path)
    snap_path = os.path.join(out, op.get("snapshot", ""))
    before = None
    if jm.sha256_file(snap_path) != op.get("snapshot_sha256"):
        violations.append("the snapshot taken at hand-off time is missing or was changed; the "
                          "write scope cannot be checked")
    else:
        before = read_json(snap_path).get("files") or {}

    # 2. the result file and its schema
    result = None
    rp = os.path.join(hdir, "result.json")
    if not os.path.isfile(rp):
        violations.append("no result file at handoffs/%s/result.json" % args.id)
    else:
        extra = ["--work-order", order_path] if order else []
        errs = run_validator("handoff_result", rp, extra)
        if errs and any("could not run" in e for e in errs):
            print("ERROR: %s" % errs[0], file=sys.stderr)
            return refuse(errs, 3)
        for e in errs[:MAX_SHOWN]:
            violations.append("result: " + e)
        if not errs:
            result = read_json(rp)

    # 3. outputs: recompute every hash, never trust the claim
    if result:
        for o in result.get("outputs") or []:
            actual = jm.sha256_file(abs_of(out, project, o["path"]))
            if actual is None:
                violations.append("output '%s' does not exist" % o["path"])
            elif actual != o["sha256"]:
                violations.append("output '%s': claimed hash does not match the file" % o["path"])
        if result.get("status") == "done" and order:
            for p in order.get("expected_outputs") or []:
                if not os.path.isfile(abs_of(out, project, p)):
                    violations.append("expected output '%s' does not exist" % p)

    # 4. write scope: what really changed on disk
    n_changes = 0
    if before is not None and order:
        after = snapshot(out, project, proj_rel, jm)
        changes = diff_snapshots(before, after)
        n_changes = len(changes)
        allowed = order.get("allowed_write_paths") or []
        protected = order.get("protected_paths") or []
        for kind, rel in changes:
            if matches(protected, rel, proj_rel):
                violations.append("protected path %s: %s" % (kind, rel))
            elif not matches(allowed, rel, proj_rel):
                violations.append("outside allowed_write_paths, %s: %s" % (kind, rel))
        if result:
            listed = set(norm(o["path"]) for o in result.get("outputs") or [])
            for kind, rel in changes:
                if kind != "removed" and rel not in listed \
                        and not rel.startswith("handoffs/%s/" % args.id):
                    warnings.append("changed but not listed in outputs: %s" % rel)

    # 5. journal audit: who wrote what while the hand-off was open
    actor = "worker:%s" % op.get("worker")
    for ev in events:
        if ev["seq"] <= h["seq_open"]:
            continue
        who = ev.get("actor", "main")
        if who == actor:
            if ev["type"] not in jm.WORKER_EVENT_TYPES:
                violations.append("the worker wrote a '%s' event (seq %d)" % (ev["type"], ev["seq"]))
        elif who.startswith("worker:"):
            violations.append("a different worker (%s) wrote an event (seq %d)" % (who, ev["seq"]))
        elif ev.get("src") == "agent" and ev["type"] in PRIVILEGED_TYPES:
            violations.append("main-agent event '%s' (seq %d) was recorded while the hand-off "
                              "was open; a worker must use its actor, and the main agent waits "
                              "for the worker (inline mode: use --actor %s)"
                              % (ev["type"], ev["seq"], actor))

    # 6. time budget (a warning: a slow worker is not a wrong worker)
    if order:
        try:
            t0 = calendar.timegm(time.strptime(open_ev["ts"], "%Y-%m-%dT%H:%M:%SZ"))
            minutes = (time.time() - t0) / 60.0
            if minutes > order.get("time_budget_minutes", 0) * 1.0:
                warnings.append("the hand-off took %.0f minutes (budget %d)"
                                % (minutes, order["time_budget_minutes"]))
        except (ValueError, OverflowError):
            pass

    # 7. the phase artifact gates, run by the script on a done result
    gate_ran = False
    if (not violations and result and result.get("status") == "done" and order
            and order.get("artifact_gate") and phase in jm.ARTIFACT_PHASES
            and jm.run_flags(events)[0] >= 3 and jm.phase_marker(events, phase) == "start"):
        gate_ran = True
        reasons, _ = jm.run_artifact_check(j, events, phase)
        for r in reasons:
            violations.append("artifact gate: " + r)

    # 7b. the fidelity check (Phase 7.5 verifier): the report against the manifest, the plan
    #     approval and the quality gates, run by the script on a done result
    checks_ran = []
    if (not violations and result and result.get("status") == "done" and order
            and "fidelity_check" in (order.get("verify_checks") or [])):
        checks_ran.append("fidelity_check")
        fc_errors, fc_warnings, fc_code = run_fidelity_check(out, project)
        if fc_code == 4:
            print("ERROR: journal is damaged", file=sys.stderr)
        for e in fc_errors:
            violations.append("fidelity check: " + e)
        warnings.extend("fidelity check: " + w for w in fc_warnings)

    # outcome
    if violations:
        outcome = "rejected"
    elif result["status"] == "done":
        outcome = "accepted"
    else:
        outcome = result["status"]  # needs_decision or blocked
    findings = (result or {}).get("findings") or []
    counts = {"error": 0, "warning": 0, "info": 0}
    for f in findings:
        counts[f.get("severity", "info")] = counts.get(f.get("severity", "info"), 0) + 1
    questions = ((result or {}).get("open_questions") or []) if outcome == "needs_decision" else []
    payload = {
        "id": args.id, "outcome": outcome, "worker": op.get("worker"),
        "status_claimed": (result or {}).get("status"),
        "result_sha256": jm.sha256_file(rp), "violations": violations[:MAX_VIOLATIONS_STORED],
        "violation_count": len(violations), "warning_count": len(warnings),
        "changed_files": n_changes, "findings": counts, "artifact_gate_ran": gate_ran,
        "checks": checks_ran,
        "questions": [{"topic": q["topic"], "question": q["question"], "options": q["options"]}
                      for q in questions],
    }
    ev = j.append("handoff.close", phase, payload, src="script")

    print("HANDOFF_ID=%s" % args.id)
    print("HANDOFF_WORKER=%s" % op.get("worker"))
    print("HANDOFF_VERIFY=%s" % outcome)
    print("STATUS_CLAIMED=%s" % ((result or {}).get("status") or "none"))
    print("CHANGED_FILES=%d" % n_changes)
    print("ARTIFACT_GATE=%s" % ("ran" if gate_ran else "not run"))
    print("CHECKS=%s" % (",".join(checks_ran) or "none"))
    print("VIOLATION_COUNT=%d" % len(violations))
    for i, v in enumerate(violations[:MAX_SHOWN], 1):
        print("VIOLATION[%d]=%s" % (i, v))
    if len(violations) > MAX_SHOWN:
        print("VIOLATIONS_OMITTED=%d" % (len(violations) - MAX_SHOWN))
    print("WARNING_COUNT=%d" % len(warnings))
    for i, w in enumerate(warnings[:MAX_SHOWN], 1):
        print("WARNING[%d]=%s" % (i, w))
    if result:
        print("SUMMARY=%s" % " ".join(str(result.get("summary") or "").split())[:300])
        print("FINDING_COUNTS=error:%d warning:%d info:%d"
              % (counts["error"], counts["warning"], counts["info"]))
        for i, f in enumerate(findings[:MAX_SHOWN], 1):
            print("FINDING[%d]=%s %s%s" % (i, f.get("severity"),
                                           ("[%s] " % f["id"]) if f.get("id") else "",
                                           " ".join(str(f.get("text")).split())[:300]))
        if len(findings) > MAX_SHOWN:
            print("FINDINGS_OMITTED=%d" % (len(findings) - MAX_SHOWN))
    for q in questions:
        print("QUESTION[%s]=%s" % (q["topic"], q["question"]))
        print("OPTIONS[%s]=%s" % (q["topic"], " | ".join(q["options"])))
    print("EVENT_SEQ=%d" % ev["seq"])
    if outcome == "accepted":
        print("RESULT=pass")
        return 0
    print("RESULT=fail")
    if outcome == "needs_decision":
        print("NEXT=ask the user each question, record the answer verbatim with journal.py "
              "decision --topic <topic>, then handoff.py create ... --supersedes %s" % args.id)
        return 8
    if outcome == "blocked":
        return 9
    print("NEXT=the result is not accepted: fix the violations (revert what is out of scope), "
          "then create a new hand-off, or do the work yourself")
    return 1


def cmd_abandon(args):
    refuse_unless_main(args)
    jm = journal_module()
    j = need_journal(args, jm)
    if not args.reason or len(args.reason.strip()) < 8:
        return refuse(["--reason needs at least 8 characters"], 2)
    with j.locked():
        loaded = j.read()
        if damaged(loaded):
            return 4
        events = loaded[0]
        h = jm.handoffs_of(events).get(args.id)
        if not h:
            return refuse(["no hand-off %s" % args.id], 1)
        if h["status"] != "open":
            return refuse(["hand-off %s is already closed (%s)" % (args.id, h["status"])], 1)
        ev = j.append("handoff.close", events[h["seq_open"] - 1].get("phase"),
                      {"id": args.id, "outcome": "abandoned", "worker": h["worker"],
                       "reason": args.reason.strip()[:300], "violations": [],
                       "violation_count": 0, "questions": []}, src="script")
    print("HANDOFF_ID=%s" % args.id)
    print("HANDOFF_VERIFY=abandoned")
    print("EVENT_SEQ=%d" % ev["seq"])
    print("RESULT=pass")
    return 0


def cmd_status(args):
    jm = journal_module()
    j = need_journal(args, jm)
    events, problems, torn = j.read()
    if problems or torn:
        print("ERROR: journal is damaged", file=sys.stderr)
        return 4
    hs = jm.handoffs_of(events)
    items = sorted(hs.items())
    if args.id:
        items = [(k, v) for k, v in items if k == args.id]
        if not items:
            print("ERROR: no hand-off %s" % args.id, file=sys.stderr)
            return 1
    print("HANDOFF_COUNT=%d" % len(items))
    for hid, h in items:
        print("HANDOFF[%s]=%s worker=%s phase=%s mode=%s" % (
            hid, h["status"], h["worker"], h["phase"], h["mode"]))
    print("OPEN_COUNT=%d" % len([1 for _, h in items if h["status"] == "open"]))
    return 0


def build_parser():
    ap = argparse.ArgumentParser(description="Board Migrator hand-off contract")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"),
                    help="the ./output directory of the run (default ./output)")
    ap.add_argument("--actor", default=os.environ.get("BOARDMIG_ACTOR", "main"),
                    help="'main' (default) or 'worker:<name>'; a worker may only read")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("create")
    p.add_argument("--worker")
    p.add_argument("--phase")
    p.add_argument("--task")
    p.add_argument("--preset", choices=["fidelity"],
                   help="a ready-made order: fidelity = the Phase 7.5 verifier")
    p.add_argument("--check", action="append", choices=list(CHECKS),
                   help="verify also runs this check on a done result")
    p.add_argument("--mode", choices=["subagent", "inline"], default="subagent")
    p.add_argument("--input", action="append", help="a file or folder the worker reads")
    p.add_argument("--allow", action="append", help="glob the worker may write (relative to output/)")
    p.add_argument("--expect", action="append", help="file a finished worker must write")
    p.add_argument("--forbid", action="append", help="an extra forbidden action")
    p.add_argument("--decision", action="append", help="journal decision topic to copy into the order")
    p.add_argument("--minutes", type=int, default=30)
    p.add_argument("--artifact-gate", action="store_true",
                   help="verify also runs the phase artifact checks of journal.py on a done result")
    p.add_argument("--supersedes", help="the needs_decision hand-off this one re-dispatches")
    p.set_defaults(fn=cmd_create)

    p = sub.add_parser("prompt")
    p.add_argument("--id", required=True)
    p.set_defaults(fn=cmd_prompt)

    p = sub.add_parser("verify")
    p.add_argument("--id", required=True)
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("abandon")
    p.add_argument("--id", required=True)
    p.add_argument("--reason")
    p.set_defaults(fn=cmd_abandon)

    p = sub.add_parser("status")
    p.add_argument("--id")
    p.set_defaults(fn=cmd_status)
    return ap


def main(argv=None):
    try:
        sys.stdout.reconfigure(errors="replace")
    except (AttributeError, ValueError):
        pass
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    jm = journal_module()
    if not jm.ACTOR_RE.match(args.actor):
        print("ERROR: invalid --actor '%s'" % args.actor, file=sys.stderr)
        return 2
    if getattr(args, "id", None) and not ID_RE.match(args.id):
        print("ERROR: invalid --id '%s' (expected H-001, H-002, ...)" % args.id, file=sys.stderr)
        return 2
    if getattr(args, "supersedes", None) and not ID_RE.match(args.supersedes):
        print("ERROR: invalid --supersedes '%s'" % args.supersedes, file=sys.stderr)
        return 2
    try:
        return args.fn(args)
    except jm.JournalError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
