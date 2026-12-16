#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - session journal (run state, decisions, approvals, resume)
# =============================================================================
#
# Purpose: An append-only, hash-chained record of one migration run, stored at
#          <out>/.boardmig/journal.jsonl (default <out> = ./output). It lets a
#          run be resumed after the session dies, stops a later session from
#          re-asking decided questions, and binds plan approvals to the exact
#          artifact hashes the user saw.
#
# Trust model (read this): the AGENT calls this script, so the journal is an
#          audit trail and resume aid, NOT a security boundary. Every event
#          carries src="script" when this script computed the fact itself
#          (file hashes, tree hashes, build results, tool versions) and
#          src="agent" when the agent reported it (decisions, approvals as
#          relayed from the user). A reader should weight them
#          differently. Deleting trailing lines is not detectable by the hash
#          chain alone; run_state.json records the head hash to catch that.
#
# Standard library only. Python 3.8+.
#
# Usage:
#   python journal.py [--out DIR] <command> [args]
#
# Commands:
#   init          Create the journal and record the environment fingerprint.
#   emit          Append a general event (phase.start/end/skip, artifact.write,
#                 flash.done, flash.skipped, note, error, lesson.candidate,
#                 memory.search). phase.start / phase.end run the gate guards.
#   build-result  Record a build outcome (called by bm.py build).
#   decision      Record a user decision (--topic ... --answer ...) or look one
#                 up (--find TOPIC / --list) so it is not asked twice.
#   approve       Record a user approval bound to artifact hashes (or --reject).
#   milestone     start / complete a Phase 7 milestone (guards enforced).
#   gate-check    Check that a phase may start (exit 0 pass, 1 fail).
#   artifact-check  Run the artifact checks a phase needs before it can end
#                 (guards >= 3), journal the result (src=script) and print it.
#   resume        Verify the chain, compare the environment, reconcile the
#                 project tree, and print a context pack.
#   verify        Verify the hash chain only.
#   state         Rebuild and print run_state.json.
#
# Global option --actor main|worker:<name> (or env BOARDMIG_ACTOR): a worker (Step 6b,
#             see scripts/handoff.py) may only read, run the checks and emit
#             note/error/artifact.write events; every other command is refused
#             with exit 5. Events of a worker carry an 'actor' field.
#
# Exit codes: 0 ok | 1 guard/validation failure | 2 usage | 3 no journal
#             4 chain broken | 5 refused for a worker actor | 6 journal already exists
# =============================================================================

import argparse
import contextlib
import datetime
import hashlib
import json
import os
import platform
import re
import shutil
import subprocess
import sys
import time
import uuid

SCHEMA_VERSION = "1.0"
GENESIS = "0" * 64
PHASES = ["0", "1", "2", "3", "4", "5", "6", "7", "7.5", "8", "9"]
# Version of the guard set recorded in run.init. Journals created by older
# skill versions have no value (treated as 1) and are not blocked by the
# carry-in and memory-reflection guards that were added with version 2, or by
# the artifact guards added with version 3 (phase.end needs valid artifacts), or
# by the quality gates added with version 4 (milestone complete and phase.end
# 7.5 need passing stub scan, warning gate and registration check results, the
# approved guideline hash and approved deviations), or by the Phase 1 inventory
# guard added with version 5 (phase.end 1 needs analysis/feature_inventory.json
# and analysis/hardware_inventory.json; phase.end also writes a checkpoint), or by
# the structure guard added with version 6 (CRITICAL RULE 21: phase.end 4 warns
# about a path_map that does not cover the source tree, phase.end 7.5 needs the
# delivered project to match the path_map), or by the config guard added with
# version 7 (phase.end 0 needs a config.resolved and an sdk.ready event), or by the input
# index guard added with version 8 (phase.end 1 needs an inputs.indexed event and every
# document citation in the Phase 1 analysis files must point to a page of the index), or
# by the table guard added with version 9 (phase.end 1 needs a valid reliability and the
# citation it needs on every pin, net and inventory fact; facts that rest only on a PDF
# are listed in unverified_facts.md, which the plan approval must bind before Phase 6), or
# by the config sign-off guard added with version 10 (a config.resolved event with the
# outcome found, updated or generated needs the user's approving answer, and phase.end 0
# is refused when the config file changed after that answer), or by the launch notice gate
# added with version 11 (no phase may start before the user answered the launch notice with
# Continue; 'journal.py disclaimer --answer' records it, a Stop answer blocks the run), or
# by the end-to-end gate added with version 12 (phase 7 ends only after the last milestone
# 'end_to_end' got the user's own sign-off, 'approve --gate milestone:end_to_end', or after
# the user chose to skip it, a decision with the topic 'end_to_end_skip'; the opt-out
# 'milestone_signoff_opt_out' never covers this milestone), or by the install probe guard
# added with version 13 (phase.end 0 needs an install.probe event, written by 'journal.py
# install-probe --outcome ...' after 'bm.py probe' and, when something was missing, the
# install guide; the outcomes installed_reload and declined pass with a warning).
GUARDS_VERSION = 13
END_TO_END = "end_to_end"
END_TO_END_SKIP = "end_to_end_skip"
UNVERIFIED_FILE = "unverified_facts.md"
INPUTS_CITATION_FILES = ("analysis/net_pin_map.json", "analysis/hardware_inventory.json",
                         "analysis/feature_inventory.json")
CONFIG_OUTCOMES = ("found", "updated", "generated", "declined")
SDK_OUTCOMES = ("already_registered", "installed_local", "installed_archive",
                "installed_remote", "declined", "no_mcp")
WARN_OUTCOMES = ("declined", "no_mcp")  # pass the phase 0 gate with a warning
INSTALL_OUTCOMES = ("none_missing", "installed", "installed_reload", "declined", "not_windows")
INSTALL_WARN_OUTCOMES = ("installed_reload", "declined")  # pass the phase 0 gate with a warning
# Config outcomes that need the user's sign-off (guards >= 10), and the words that approve.
SIGNOFF_OUTCOMES = ("found", "updated", "generated")
# "Accept as is" is the first option of the Phase 0 question, so "accept" must match as well as
# "accepted" (the old pattern 'accepted?' only matched 'accepte' and 'accepted').
SIGNOFF_RX = re.compile(r"^\s*(?:approve[ds]?|accept(?:ed)?|confirm(?:ed)?|yes|y|ok|okay)\b", re.I)
# The launch notice asks Continue or Stop, so "continue" and "proceed" approve there too.
CONTINUE_RX = re.compile(r"^\s*(?:continue|proceed|go on|go ahead|approve[ds]?|accept(?:ed)?|"
                         r"confirm(?:ed)?|yes|y|ok|okay)\b", re.I)
VALIDATOR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "validate_artifact.py")
# The clock check lives in the pin-clock-config skill (the folder next to this
# skill's folder); see clock_script().
CLOCK_CHECK = "clock_check.py"
# Phases that cannot end (guards >= 3) until their artifacts exist and validate.
ARTIFACT_PHASES = ("1", "2", "3", "4", "6", "7.5")
PIN_CLOCK_FILES = ("pin_mux.c", "pin_mux.h", "clock_config.c", "clock_config.h")
VERDICT_RE = re.compile(r"\b(INFEASIBLE|FEASIBLE[ -]WITH[ -]MITIGATIONS|FEASIBLE)\b")
MAX_REASONS = 8
REFLECT_PHASES = ("2", "6", "7.5")  # phases that cannot end without a lesson or a skip
PLAN_GATE = "plan"
PLAN_GATE_REQUIRED = ("layer_map.json", "migration_manifest.json")
GUIDELINES_FILE = "effective_guidelines.md"  # also bound to the plan approval (guards >= 4)
# Result events written only by scripts (not in EMIT_ALLOWED) that the quality
# gates (guards >= 4) read: (event type, label, script).
QUALITY_EVENTS = (
    ("stub.scan", "stub scan", "stub_scan.py"),
    ("warning.gate", "warning gate", "warning_gate.py"),
    ("registration.check", "registration check", "check_registration.py"),
)
REPARSE_POINT = 0x400  # Windows FILE_ATTRIBUTE_REPARSE_POINT (junctions, symlinks)
LINK_DIR_NAMES = ("__repo__",)  # the link to the read-only EVK SDK of a freestanding project
PLAN_APPROVED_FROM = PHASES.index("5")  # phases >= 5 need a valid plan approval
EMIT_ALLOWED = (
    "phase.start", "phase.end", "phase.skip", "artifact.write", "flash.done",
    "flash.skipped", "note", "error", "memory.search",
)
# Actors (Step 6b). 'main' is the main agent; 'worker:<name>' is a worker that
# handoff.py created a work order for. Events of a worker carry an 'actor' field;
# events of the main agent do not (so the hashes of older journals are unchanged).
# This is an honest-agent guard, not a security boundary (see references/handoff.md).
ACTOR_RE = re.compile(r"^(main|worker:[a-z][a-z0-9_-]{1,30})$")
CURRENT_ACTOR = None  # set by main() for the length of one command
# What a worker may emit with 'emit' and what handoff.py verify accepts from a worker.
WORKER_EMIT_ALLOWED = ("artifact.write", "note", "error")
WORKER_EVENT_TYPES = (
    "artifact.write", "note", "error", "artifact.check", "build.result", "stub.scan",
    "warning.gate", "registration.check", "carry.verify", "memory.search",
    "debug.budget", "clock.runtime",
)
WORKER_COMMANDS = ("brief", "gate-check", "artifact-check", "verify", "state", "build-result")
LOCK_TRIES = 200  # times 0.1 s
READ_RETRIES = 40  # times 0.05 s, only while another process holds the lock
STATE_REPLACE_TRIES = 8
# What a fresh agent needs on disk to work on a phase (relative to <out>). 'brief'
# prints the hash of each one, or 'missing'; a phase.end checkpoint records them.
PHASE_INPUTS = {
    "1": (),
    "2": ("analysis/source_summary.md", "analysis/net_pin_map.json",
          "analysis/feature_inventory.json", "analysis/hardware_inventory.json"),
    "3": ("analysis/source_summary.md", "analysis/feature_inventory.json", "feasibility.md"),
    "4": ("layer_map.json", "layer_map.md", "feasibility.md", "analysis/feature_inventory.json",
          "analysis/hardware_inventory.json", "analysis/net_pin_map.json"),
    "5": ("layer_map.json", "migration_manifest.json", "migration_plan.md",
          GUIDELINES_FILE),
    "6": ("migration_manifest.json", "analysis/net_pin_map.json",
          "analysis/hardware_inventory.json"),
    "7": ("layer_map.json", "migration_manifest.json", GUIDELINES_FILE, "pin_info.json",
          "migration_log.md"),
    "7.5": ("migration_manifest.json", "migration_log.md"),
    "8": ("migration_manifest.json", "migration_log.md", "fidelity_report.md", "layer_map.json"),
}
BRIEF_MAX = 25  # lines per list in 'brief'
TREE_EXTS = (
    ".c", ".h", ".s", ".S", ".cpp", ".hpp", ".cmake", ".txt", ".json", ".yml",
    ".yaml", ".ld", ".icf", ".md", ".cfg", ".mex", ".xml", ".conf", ".bat",
    ".sh", ".py",
)
TREE_NAMES = ("CMakeLists.txt", "Kconfig", "prj.conf")
TREE_SKIP_DIRS = (".git", ".boardmig", "__pycache__", ".vscode", ".idea")


class JournalError(Exception):
    pass


# ----------------------------------------------------------------------------
# small helpers
# ----------------------------------------------------------------------------
def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def canonical(obj):
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def sha256_bytes(data):
    return hashlib.sha256(data).hexdigest()


def sha256_file(path):
    h = hashlib.sha256()
    try:
        with open(path, "rb") as f:
            for chunk in iter(lambda: f.read(1 << 20), b""):
                h.update(chunk)
    except (IOError, OSError):
        return None
    return h.hexdigest()


def norm_path(out, p):
    """Store paths relative to <out> (forward slashes) when inside it."""
    ap = os.path.abspath(p)
    try:
        rel = os.path.relpath(ap, out)
    except ValueError:
        return ap.replace("\\", "/")
    if rel.startswith(".."):
        return ap.replace("\\", "/")
    return rel.replace("\\", "/")


def resolve_path(out, stored):
    if os.path.isabs(stored):
        return stored
    return os.path.join(out, stored)


def hash_artifacts(out, paths):
    result = {}
    for p in paths or []:
        ap = p if os.path.isabs(p) else os.path.abspath(p)
        if not os.path.exists(ap) and not os.path.isabs(p):
            alt = os.path.join(out, p)
            if os.path.exists(alt):
                ap = alt
        digest = sha256_file(ap)
        if digest is None:
            raise JournalError("artifact not readable: %s" % p)
        result[norm_path(out, ap)] = digest
    return result


def is_link(path):
    """True for a symbolic link or a Windows junction (os.walk follows junctions)."""
    if os.path.islink(path):
        return True
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return bool(attrs & REPARSE_POINT)


def tree_hash(project_dir, skip_links=False):
    """Hash of the project's source-like files. Build dirs are skipped.

    skip_links=True also skips links and junctions and the "__repo__" link folder
    (the read-only EVK SDK). The quality gates use it, so they hash only what the
    migration writes; milestone.complete keeps the older default so the hashes of
    existing journals stay comparable."""
    if not project_dir or not os.path.isdir(project_dir):
        return None
    entries = []
    for root, dirs, files in os.walk(project_dir):
        dirs[:] = sorted(
            d for d in dirs
            if d not in TREE_SKIP_DIRS
            and not os.path.exists(os.path.join(root, d, "CMakeCache.txt"))
            and not os.path.exists(os.path.join(root, d, "build.ninja"))
            and not (skip_links and (d in LINK_DIR_NAMES
                                     or is_link(os.path.join(root, d))))
        )
        for fn in sorted(files):
            if fn in TREE_NAMES or fn.endswith(TREE_EXTS):
                fp = os.path.join(root, fn)
                digest = sha256_file(fp)
                if digest:
                    rel = os.path.relpath(fp, project_dir).replace("\\", "/")
                    entries.append((rel, digest))
    entries.sort()
    return sha256_bytes(canonical(entries).encode("ascii"))


def sdk_fingerprint(sdk):
    if not sdk or not os.path.isdir(sdk):
        return "unavailable"
    h = hashlib.sha256()
    found = 0
    names = ["SW-Content-Register.txt", ".version", "west.yml"]
    try:
        top = sorted(os.listdir(sdk))
    except OSError:
        return "unavailable"
    for fn in top:
        low = fn.lower()
        if fn in names or ("manifest" in low and low.endswith(".xml")):
            d = sha256_file(os.path.join(sdk, fn))
            if d:
                h.update((fn + ":" + d).encode("ascii", "replace"))
                found += 1
    if not found:
        h.update(canonical(top).encode("ascii", "replace"))
        return "listing:" + h.hexdigest()[:16]
    return "manifest:" + h.hexdigest()[:16]


def tool_versions():
    versions = {}
    for name in ("arm-none-eabi-gcc", "cmake", "ninja"):
        exe = shutil.which(name)
        if not exe:
            versions[name] = None
            continue
        try:
            p = subprocess.run([exe, "--version"], stdout=subprocess.PIPE,
                               stderr=subprocess.STDOUT, timeout=10)
            line = p.stdout.decode("utf-8", "replace").strip().splitlines()
            versions[name] = line[0].strip() if line else "unknown"
        except Exception:
            versions[name] = "unknown"
    versions["python"] = "%d.%d.%d" % sys.version_info[:3]
    return versions


def environment_fingerprint(sdk, config_path):
    return {
        "sdk": sdk_fingerprint(sdk),
        "tools": tool_versions(),
        "config_sha256": sha256_file(config_path) if config_path else None,
        "platform": platform.system(),
    }


def fingerprint_drift(old, new):
    drift = []
    if old.get("sdk") != new.get("sdk"):
        drift.append("SDK fingerprint changed: %s -> %s" % (old.get("sdk"), new.get("sdk")))
    if old.get("config_sha256") != new.get("config_sha256"):
        drift.append("migration config changed")
    ot, nt = old.get("tools") or {}, new.get("tools") or {}
    for k in sorted(set(ot) | set(nt)):
        if ot.get(k) != nt.get(k):
            drift.append("tool %s changed: %s -> %s" % (k, ot.get(k), nt.get(k)))
    return drift


# ----------------------------------------------------------------------------
# the journal
# ----------------------------------------------------------------------------
class Journal(object):
    def __init__(self, out, actor=None):
        self.out = os.path.abspath(out)
        self.dir = os.path.join(self.out, ".boardmig")
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.lock_path = os.path.join(self.dir, "journal.lock")
        self.state_path = os.path.join(self.dir, "run_state.json")
        self.actor = actor or CURRENT_ACTOR or os.environ.get("BOARDMIG_ACTOR") or "main"
        self._held = 0  # re-entrancy count of this instance (not shared between threads)

    def exists(self):
        return os.path.isfile(self.path)

    def read(self):
        """Return (events, problems, torn_tail). A reader that sees a damaged tail while
        another process holds the lock (an append in flight) waits and reads again."""
        for attempt in range(READ_RETRIES):
            events, problems, torn = self._read_once()
            if not (problems or torn) or self._held:
                return events, problems, torn
            # the writer may have finished (and released the lock) between our read and
            # this check, so a damaged read is always tried again a few times
            if attempt >= 2 and not os.path.exists(self.lock_path):
                return events, problems, torn
            time.sleep(0.05)
        return self._read_once()

    def _read_once(self):
        events, problems, torn = [], [], False
        if not self.exists():
            return events, problems, torn
        with open(self.path, "rb") as f:
            raw = f.read()
        lines = raw.split(b"\n")
        if lines and lines[-1] == b"":
            lines.pop()
        elif lines:
            torn = True  # no trailing newline: last write was cut short
        prev = GENESIS
        for i, line in enumerate(lines):
            try:
                ev = json.loads(line.decode("utf-8"))
            except Exception:
                if i == len(lines) - 1:
                    torn = True
                problems.append("line %d: not valid JSON" % (i + 1))
                break
            body = dict(ev)
            claimed = body.pop("hash", None)
            if ev.get("seq") != len(events) + 1:
                problems.append("line %d: sequence gap (expected %d, got %s)"
                                % (i + 1, len(events) + 1, ev.get("seq")))
            if ev.get("prev") != prev:
                problems.append("line %d: prev hash mismatch" % (i + 1))
            if sha256_bytes(canonical(body).encode("ascii")) != claimed:
                problems.append("line %d: content hash mismatch" % (i + 1))
            events.append(ev)
            prev = claimed
        return events, problems, torn

    def _acquire(self):
        if self._held:
            self._held += 1
            return
        os.makedirs(self.dir, exist_ok=True)
        for _ in range(LOCK_TRIES):
            try:
                fd = os.open(self.lock_path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode("ascii"))
                os.close(fd)
                self._held = 1
                return
            except OSError:
                try:
                    if time.time() - os.path.getmtime(self.lock_path) > 30:
                        # a lock older than 30 s is stale; only one process wins the rename
                        stale = "%s.stale.%d.%s" % (self.lock_path, os.getpid(),
                                                    uuid.uuid4().hex[:8])
                        os.replace(self.lock_path, stale)
                        os.remove(stale)
                        continue
                except OSError:
                    pass
                time.sleep(0.1)
        raise JournalError("could not acquire journal lock: %s" % self.lock_path)

    def _release(self):
        if self._held > 1:
            self._held -= 1
            return
        self._held = 0
        try:
            os.remove(self.lock_path)
        except OSError:
            pass

    @contextlib.contextmanager
    def locked(self):
        """Hold the journal lock (re-entrant for this instance). Every command that
        rewrites the journal or the state file runs inside it."""
        self._acquire()
        try:
            yield self
        finally:
            self._release()

    def append(self, etype, phase=None, payload=None, src="agent"):
        if not ACTOR_RE.match(str(self.actor)):
            raise JournalError("invalid actor '%s' (expected 'main' or 'worker:<name>')"
                               % self.actor)
        self._acquire()
        try:
            events, problems, torn = self.read()
            if problems or torn:
                raise JournalError("journal is damaged (%s); run 'resume' to inspect"
                                   % ("; ".join(problems) or "torn tail"))
            prev = events[-1]["hash"] if events else GENESIS
            ev = {
                "seq": len(events) + 1,
                "ts": utc_now(),
                "type": etype,
                "phase": phase,
                "src": src,
                "payload": payload or {},
                "prev": prev,
            }
            if self.actor != "main":
                ev["actor"] = self.actor
            ev["hash"] = sha256_bytes(canonical(ev).encode("ascii"))
            os.makedirs(self.dir, exist_ok=True)
            with open(self.path, "ab") as f:
                f.write((canonical(ev) + "\n").encode("ascii"))
                f.flush()
                os.fsync(f.fileno())
            events.append(ev)
            self.write_state(events)
        finally:
            self._release()
        return ev

    # -- derived state -------------------------------------------------------
    def write_state(self, events=None):
        with self.locked():
            if events is None:
                events, _, _ = self.read()
            st = derive_state(events, self.out)
            tmp = "%s.%d.%s.tmp" % (self.state_path, os.getpid(), uuid.uuid4().hex[:8])
            with open(tmp, "w") as f:
                json.dump(st, f, indent=2, sort_keys=True)
            for attempt in range(STATE_REPLACE_TRIES):
                try:
                    os.replace(tmp, self.state_path)
                    break
                except OSError:  # Windows: a reader has the file open for a moment
                    if attempt == STATE_REPLACE_TRIES - 1:
                        try:
                            os.remove(tmp)
                        except OSError:
                            pass
                        raise
                    time.sleep(0.05)
            return st


def phase_marker(events, phase):
    """Latest of start/end/skip for a phase -> 'start' | 'end' | 'skip' | None."""
    marker = None
    for ev in events:
        if ev.get("phase") == phase and ev["type"] in ("phase.start", "phase.end", "phase.skip"):
            marker = ev["type"].split(".")[1]
    return marker


def phase_done(events, phase):
    return phase_marker(events, phase) in ("end", "skip")


def approval_status(events, gate, out):
    """Return (valid, reason, event) for the latest decision on a gate."""
    last = None
    for ev in events:
        if ev["type"] in ("gate.approve", "gate.reject") and ev["payload"].get("gate") == gate:
            last = ev
    if last is None:
        return False, "no approval recorded for gate '%s'" % gate, None
    if last["type"] == "gate.reject":
        return False, "gate '%s' was rejected" % gate, last
    for rel, want in sorted((last["payload"].get("artifacts") or {}).items()):
        have = sha256_file(resolve_path(out, rel))
        if have is None:
            return False, "approved artifact missing: %s" % rel, last
        if have != want:
            return False, "approved artifact changed since approval: %s" % rel, last
    return True, "ok", last


def milestones_of(events):
    ms = {}
    for ev in events:
        p = ev["payload"]
        if ev["type"] == "milestone.start":
            ms[p["name"]] = {"status": "in_progress", "started": ev["ts"],
                             "features": p.get("features", []), "seq_start": ev["seq"]}
        elif ev["type"] == "milestone.complete" and p.get("name") in ms:
            ms[p["name"]].update({"status": "complete", "completed": ev["ts"],
                                  "build": p.get("build"), "runtime": p.get("runtime"),
                                  "tree_hash": p.get("tree_hash"),
                                  "signoff": p.get("signoff")})
    return ms


def handoffs_of(events):
    """id -> {worker, phase, mode, status, seq_open, seq_close}. status is 'open' until
    handoff.py verify or abandon closes it with an outcome (accepted, rejected,
    needs_decision, blocked, abandoned)."""
    hs = {}
    for ev in events:
        p = ev["payload"]
        if ev["type"] == "handoff.open":
            hs[p.get("id")] = {"worker": p.get("worker"), "phase": ev.get("phase"),
                               "mode": p.get("mode"), "status": "open",
                               "seq_open": ev["seq"], "seq_close": None}
        elif ev["type"] == "handoff.close" and p.get("id") in hs:
            hs[p["id"]]["status"] = p.get("outcome") or "closed"
            hs[p["id"]]["seq_close"] = ev["seq"]
    return hs


def derive_state(events, out):
    init = next((e for e in events if e["type"] == "run.init"), None)
    st = {
        "schema_version": SCHEMA_VERSION,
        "run_id": init["payload"].get("run_id") if init else None,
        "demo_name": init["payload"].get("demo_name") if init else None,
        "event_count": len(events),
        "head_hash": events[-1]["hash"] if events else None,
        "phases": {}, "current_phase": None, "next_phase": None,
        "milestones": milestones_of(events), "decisions": {}, "approvals": {},
        "artifacts": {}, "flash": [], "lessons": [], "resumes": 0,
        "artifact_checks": {}, "assumptions": {}, "checkpoint": None,
        "handoffs": handoffs_of(events),
    }
    for p in PHASES:
        m = phase_marker(events, p)
        if m:
            st["phases"][p] = {"start": "in_progress", "end": "done", "skip": "skipped"}[m]
    in_prog = [p for p in PHASES if st["phases"].get(p) == "in_progress"]
    st["current_phase"] = in_prog[-1] if in_prog else None
    st["next_phase"] = next((p for p in PHASES if p not in st["phases"]
                             or st["phases"][p] == "in_progress"), None)
    gates = sorted(set(e["payload"].get("gate") for e in events
                       if e["type"] in ("gate.approve", "gate.reject")))
    for g in gates:
        ok, why, ev = approval_status(events, g, out)
        st["approvals"][g] = {"valid": ok, "reason": why, "seq": ev["seq"] if ev else None}
    for ev in events:
        p = ev["payload"]
        if ev["type"] == "decision":
            st["decisions"][p["topic"]] = {"answer": p.get("answer"), "seq": ev["seq"]}
        elif ev["type"] == "artifact.write":
            for rel, h in (p.get("artifacts") or {}).items():
                st["artifacts"][rel] = h
        elif ev["type"] in ("flash.done", "flash.skipped"):
            st["flash"].append({"seq": ev["seq"], "type": ev["type"],
                                "milestone": p.get("milestone"), "result": p.get("result")})
        elif ev["type"] == "artifact.check":
            st["artifact_checks"][str(ev.get("phase"))] = {
                "result": p.get("result"), "seq": ev["seq"]}
        elif ev["type"] == "lesson.candidate":
            st["lessons"].append(p.get("id"))
        elif ev["type"] == "assumption":
            st["assumptions"][p["topic"]] = {"text": p.get("text"), "seq": ev["seq"]}
        elif ev["type"] == "phase.checkpoint":
            st["checkpoint"] = {"after_phase": p.get("after_phase"),
                                "next_phase": p.get("next_phase"), "seq": ev["seq"]}
        elif ev["type"] == "run.resume":
            st["resumes"] += 1
    return st


# ----------------------------------------------------------------------------
# guards
# ----------------------------------------------------------------------------
def run_flags(events):
    """(guards_version, memory_enabled) from run.init; old journals -> (1, False)."""
    init = next((e for e in events if e["type"] == "run.init"), None)
    if not init:
        return 1, False
    p = init["payload"]
    return int(p.get("guards") or 1), bool(p.get("memory"))


def carry_reasons(events, out):
    """Every preserve-marked APPLICATION file must have been carried in verbatim."""
    guards, _ = run_flags(events)
    if guards < 2:
        return []
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import carry_in  # noqa
    res = carry_in.check(out, waived=carry_in.waived_from_events(events))
    return ["preserved file check: " + f for f in res["failures"][:20]] + (
        ["... and %d more" % (len(res["failures"]) - 20)] if len(res["failures"]) > 20 else [])


def reflection_reasons(events, since_seq, label):
    """A lesson.candidate or memory.skip event must exist after since_seq."""
    guards, memory = run_flags(events)
    if guards < 2 or not memory:
        return []
    for e in events:
        if (e["seq"] > since_seq and e.get("src") == "script"
                and e["type"] in ("lesson.candidate", "memory.skip")):
            return []
    return ["memory reflection for %s: record a lesson (memory.py propose) or an explicit "
            "'memory.py skip --reason ...' before continuing" % label]


def phase_start_seq(events, phase):
    seq = -1
    for e in events:
        if e.get("phase") == phase and e["type"] == "phase.start":
            seq = e["seq"]
    return seq


def run_project(events):
    """The project folder recorded in run.init (or None)."""
    init = next((e for e in events if e["type"] == "run.init"), None)
    if not init:
        return None
    return (init["payload"].get("paths") or {}).get("project_dir")


def latest_script_event(events, etype, since_seq, scope=None):
    """The newest script-written event of a type after since_seq (optionally of one scope)."""
    last = None
    for e in events:
        if (e["type"] == etype and e["seq"] > since_seq and e.get("src") == "script"
                and (scope is None or (e["payload"] or {}).get("scope") == scope)):
            last = e
    return last


def quality_reasons(events, project, since_seq, label, full_scan=False):
    """Guards >= 4: the stub scan, the warning gate and the registration check
    must have passed on the CURRENT project tree, and the warning gate must have
    read the log of the last passing build. Empty list when the guard does not
    apply (older journals)."""
    if run_flags(events)[0] < 4:
        return []
    cur = tree_hash(project, skip_links=True)
    if cur is None:
        return ["quality gates: project folder not found: %s" % project]
    reasons = []
    build = None
    for e in events:
        if (e["type"] == "build.result" and e["seq"] > since_seq
                and e["payload"].get("result") == "pass"):
            build = e
    if build is not None and build["payload"].get("project_hash") != cur:
        reasons.append("the project changed since the last passing build (rebuild with "
                       "bm.py build before %s)" % label)
    for etype, name, script in QUALITY_EVENTS:
        scope = "all" if (full_scan and etype == "stub.scan") else None
        ev = latest_script_event(events, etype, since_seq, scope)
        if ev is None:
            what = "stub scan of the whole project" if scope else "%s result" % name
            reasons.append("no %s journaled since %s started (run scripts/%s%s)"
                           % (what, label, script,
                              "" if not scope else ", without --files"))
            continue
        p = ev["payload"]
        if p.get("result") != "pass":
            reasons.append("the latest %s failed (%s blocking); fix it and run scripts/%s again"
                           % (name, p.get("blocking", "?"), script))
        elif p.get("project_hash") != cur:
            reasons.append("the project changed since the %s ran; run scripts/%s again"
                           % (name, script))
        elif (etype == "warning.gate" and build is not None
              and p.get("log_sha256") != build["payload"].get("log_sha256")):
            reasons.append("the warning gate did not read the log of the last passing build; "
                           "run scripts/%s again after the build" % script)
    return reasons


def plan_reasons(events, out):
    """Guards >= 4: the plan approval must still be valid and must bind the
    effective guideline file, so the guideline hash equals the approved one."""
    if run_flags(events)[0] < 4:
        return []
    ok, why, ev = approval_status(events, PLAN_GATE, out)
    if not ok:
        hint = ""
        if GUIDELINES_FILE in why:
            hint = (" (the guideline changed: run guidelines.py resolve and ask the user to "
                    "approve the plan again)")
        return ["plan gate: %s%s" % (why, hint)]
    bound = set(os.path.basename(k) for k in (ev["payload"].get("artifacts") or {}))
    if GUIDELINES_FILE not in bound:
        return ["the plan approval does not bind %s; approve the plan again with it as an "
                "--artifact" % GUIDELINES_FILE]
    return unverified_reasons(events, out, ev)


def tables_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import inputs_tables  # noqa
    return inputs_tables


def sdk_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import inputs_sdk  # noqa
    return inputs_sdk


def sdk_index_drift(events, out):
    """Warnings (never blocks) when the indexed SDK is gone or changed version (guards >= 9)."""
    if run_flags(events)[0] < 9:
        return []
    try:
        return sdk_module().drift_warnings(out)
    except Exception:
        return []


def unverified_reasons(events, out, appr=None):
    """Guards >= 9: facts that rest only on a schematic PDF (or on a document that was not
    indexed) must be listed in unverified_facts.md, and the plan approval must bind that
    list, so the user confirmed them as a whole before they reach pin and clock files."""
    if run_flags(events)[0] < 9:
        return []
    try:
        it = tables_module()
        facts, current, why = it.unverified_status(out)
    except Exception as exc:  # a broken module must not hide behind a crash
        return ["the table module could not be loaded: %s" % exc]
    if not facts:
        return []
    if not current:
        return ["unverified facts: %s (run: bm.py inputs unverified, show it to the user and "
                "approve the plan again with it as an --artifact)" % why]
    if appr is None:
        ok, _, appr = approval_status(events, PLAN_GATE, out)
        if not ok:
            return []
    bound = set(os.path.basename(k) for k in (appr["payload"].get("artifacts") or {}))
    if UNVERIFIED_FILE not in bound:
        return ["the plan approval does not bind %s (%d facts rest only on a PDF); show the "
                "list to the user and approve the plan again with it as an --artifact"
                % (UNVERIFIED_FILE, len(facts))]
    return []


def deviation_reasons(events, out):
    """Guards >= 4: every record in output/deviations.md needs a user approval."""
    if run_flags(events)[0] < 4:
        return []
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import deviations  # noqa
    return deviations.reasons(os.path.join(out, deviations.DEV_FILE), events)


def disclaimer_accepted(events):
    """True when the latest disclaimer.shown event is an accepted one."""
    ev = last_event(events, "disclaimer.shown")
    return ev is not None and ev["payload"].get("outcome") == "accepted"


def disclaimer_reasons(events):
    """Guards >= 11: the user answered the launch notice with Continue (latest answer wins)."""
    if run_flags(events)[0] < 11:
        return []
    ev = last_event(events, "disclaimer.shown")
    if ev is None:
        return ["the launch notice was not put to the user: show the text, ask Continue or "
                "Stop, STOP, then run 'journal.py disclaimer --host <host> --answer "
                "\"<their answer, verbatim>\"'"]
    if ev["payload"].get("outcome") != "accepted":
        return ["the user did not accept the launch notice (answer: %s): do nothing further "
                "and write no files; only a new Continue answer recorded with 'journal.py "
                "disclaimer --answer' reopens the run" % ev["payload"].get("answer")]
    return []


def end_to_end_skipped(events):
    """True when the user chose to skip the end_to_end milestone (a decision with the topic
    'end_to_end_skip')."""
    return any(e["type"] == "decision" and e["payload"].get("topic") == END_TO_END_SKIP
               for e in events)


def incomplete_reasons(events, ms):
    """One reason per milestone that is not complete. An 'end_to_end' milestone that the user
    chose to skip (guards >= 12) is left out, even when it was started."""
    skipped = run_flags(events)[0] >= 12 and end_to_end_skipped(events)
    return ["milestone '%s' is not complete" % name for name, m in sorted(ms.items())
            if m["status"] != "complete" and not (skipped and name == END_TO_END)]


def end_to_end_reasons(events):
    """Guards >= 12: Phase 7 ends only after the last milestone 'end_to_end' got the user's
    own sign-off, or after the user chose to skip it. The general opt-out
    'milestone_signoff_opt_out' does not cover it."""
    if run_flags(events)[0] < 12 or end_to_end_skipped(events):
        return []
    m = milestones_of(events).get(END_TO_END)
    if m is None:
        return ["no '%s' milestone: after the last feature milestone run 'journal.py milestone "
                "start --name %s', test everything that can be tested, list the manual steps "
                "for the user, STOP, and wait for their result. Or, when the user chose to "
                "skip it, record 'journal.py decision --topic %s --answer \"<verbatim>\"'"
                % (END_TO_END, END_TO_END, END_TO_END_SKIP)]
    if m["status"] == "complete" and m.get("signoff") != "approved":
        return ["milestone '%s' has no sign-off of the user's own (it needs 'approve --gate "
                "milestone:%s', the general opt-out does not count)" % (END_TO_END, END_TO_END)]
    return []


def gate_reasons(events, phase, out):
    """Reasons the given phase may NOT start. Empty list = may start."""
    reasons = []
    if phase not in PHASES:
        return ["unknown phase '%s' (valid: %s)" % (phase, ", ".join(PHASES))]
    if not any(e["type"] == "run.init" for e in events):
        return ["no run.init event: run 'journal.py init' first"]
    reasons.extend(disclaimer_reasons(events))
    idx = PHASES.index(phase)
    if idx > 0:
        prev = PHASES[idx - 1]
        if not phase_done(events, prev):
            reasons.append("phase %s has not ended (record phase.end or phase.skip first)" % prev)
    if idx >= PLAN_APPROVED_FROM:
        ok, why, _ = approval_status(events, PLAN_GATE, out)
        if not ok:
            reasons.append("plan gate: %s (phase 4 approval is required before phase %s)"
                           % (why, phase))
    if phase == "6":
        reasons.extend(unverified_reasons(events, out))
    if phase == "7.5":
        ms = milestones_of(events)
        if not ms:
            reasons.append("no milestones recorded in phase 7")
        reasons.extend(incomplete_reasons(events, ms))
        reasons.extend(end_to_end_reasons(events))
        reasons.extend(carry_reasons(events, out))
    if phase == "8" and not os.path.isfile(os.path.join(out, "fidelity_report.md")):
        reasons.append("fidelity_report.md not found in %s" % out)
    return reasons


def end_reasons(events, phase, out):
    """Reasons a phase may NOT be ended."""
    reasons = []
    if phase_marker(events, phase) != "start":
        reasons.append("phase %s was not started" % phase)
    if phase == "4":
        ok, why, _ = approval_status(events, PLAN_GATE, out)
        if not ok:
            reasons.append("plan gate: %s" % why)
        else:
            reasons.extend(unverified_reasons(events, out))
    if phase == "7":
        ms = milestones_of(events)
        if not ms:
            reasons.append("no milestones recorded")
        reasons.extend(incomplete_reasons(events, ms))
        reasons.extend(end_to_end_reasons(events))
        reasons.extend(carry_reasons(events, out))
    if phase == "7.5" and run_flags(events)[0] < 3 \
            and not os.path.isfile(os.path.join(out, "fidelity_report.md")):
        # guards >= 3 report a missing file through artifact_reasons() instead
        reasons.append("fidelity_report.md not found in %s" % out)
    if phase == "7.5" and phase_marker(events, phase) == "start":
        reasons.extend(plan_reasons(events, out))
        reasons.extend(quality_reasons(events, run_project(events), -1, "phase 7.5",
                                       full_scan=True))
        reasons.extend(deviation_reasons(events, out))
    if phase in REFLECT_PHASES and phase_marker(events, phase) == "start":
        reasons.extend(reflection_reasons(events, phase_start_seq(events, phase),
                                          "phase " + phase))
    for hid, h in sorted(handoffs_of(events).items()):
        if h["status"] == "open" and h["phase"] == phase:
            reasons.append("hand-off %s (worker %s) is still open: run handoff.py verify "
                           "--id %s, or handoff.py abandon" % (hid, h["worker"], hid))
    if phase == "9":
        _, memory = run_flags(events)
        if memory and not any(e["type"] == "memory.publish" for e in events):
            reasons.append("no memory.publish event: run 'memory.py publish' (or record "
                           "phase.skip with a reason if memory is off)")
    return reasons


# ----------------------------------------------------------------------------
# artifact guards (guards >= 3)
#
# A phase listed in ARTIFACT_PHASES cannot end until the artifacts it must
# leave behind exist and pass their checks. The schema and cross-artifact
# checks are done by validate_artifact.py, run as a subprocess so that this
# file stays standard-library only. Each run is journaled as an
# 'artifact.check' event with src=script, bound to the hashes it checked.
# ----------------------------------------------------------------------------
def read_text(path):
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as f:
            return f.read()
    except (IOError, OSError):
        return None


def run_paths(events):
    init = next((e for e in events if e["type"] == "run.init"), None)
    return (init["payload"].get("paths") or {}) if init else {}


def structure_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import structure_check  # noqa
    return structure_check


def structure_gate(j, events, phase):
    """Guards >= 6 (CRITICAL RULE 21): compare the path_map with the source tree (phase 4)
    or with the delivered project (phase 7.5). Journals a script-only structure.check event
    and prints a STRUCTURE_CHECK= line. Returns the blocking reasons: none at phase 4
    (every finding is a warning there), the errors at phase 7.5. A run without a source
    project folder (the source is an idea) is skipped."""
    paths = run_paths(events)
    project = paths.get("project_dir") if phase == "7.5" else None
    try:
        sc = structure_module()
        rep = sc.run(j.out, paths.get("source_project"), project)
        payload = sc.event_payload(j.out, rep, project)
    except Exception as exc:  # a broken check must not hide behind a crash
        msg = "structure check could not run: %s" % exc
        if phase == "7.5":
            return [msg]
        print("WARN: " + msg)
        return []
    j.append("structure.check", phase, payload, src="script")
    print("STRUCTURE_CHECK=%s scope=%s kept=%s moved=%s replaced=%s dropped=%s unmapped=%s"
          % (payload["result"], payload["scope"], payload["kept"], payload["moved"],
             payload["replaced"], payload["dropped"], payload["unmapped"]))
    shown = rep.lines("error") + (rep.lines("warn") if phase == "4" else [])
    if phase == "4":
        for line in shown[:10]:
            print("WARN: structure: " + line)
        if len(shown) > 10:
            print("WARN: structure: ... and %d more (run structure_check.py plan)" % (len(shown) - 10))
        return []
    return ["structure: " + line for line in rep.lines("error")[:15]] + (
        ["structure: ... and %d more (run structure_check.py delivered)" % (len(rep.errors) - 15)]
        if len(rep.errors) > 15 else [])


def config_reasons(events):
    """Guards >= 7: phase 0 cannot end before the config and the SDK were resolved.
    A declined config or a missing MCP server passes with a warning."""
    reasons = []
    cev = last_event(events, "config.resolved")
    sev = last_event(events, "sdk.ready")
    if cev is None:
        reasons.append("no config.resolved event: run 'init_config.py find' (bm.py config "
                       "find), then 'journal.py config-resolved --outcome ...'")
    elif cev["payload"].get("outcome") in WARN_OUTCOMES:
        print("WARN: the migration config was %s; the run continues without a config file"
              % cev["payload"].get("outcome"))
    elif run_flags(events)[0] >= 10:
        reasons.extend(config_signoff_reasons(cev["payload"]))
    if sev is None:
        reasons.append("no sdk.ready event: run 'bm.py config sdk-check', register the SDK, "
                       "then 'journal.py sdk-ready --outcome ...'")
    elif sev["payload"].get("outcome") in WARN_OUTCOMES:
        print("WARN: SDK registration outcome '%s'; Phase 5 may have to hand-author the "
              "build files" % sev["payload"].get("outcome"))
    return reasons


def install_probe_reasons(events):
    """Guards >= 13: phase 0 cannot end before the install probe (Step A0) was recorded.
    A reload still pending or a declined install passes with a warning."""
    ev = last_event(events, "install.probe")
    if ev is None:
        return ["no install.probe event: run 'bm.py probe', test its AGENT_CHECK lines, follow "
                "the installer skill (/board-migrator-installer) for what is missing, then 'journal.py "
                "install-probe --outcome ...'"]
    if ev["payload"].get("outcome") in INSTALL_WARN_OUTCOMES:
        print("WARN: install probe outcome '%s'; a tool may still be missing (see the board-migrator-installer skill)"
              % ev["payload"].get("outcome"))
    return []


def config_signoff_reasons(payload):
    """Guards >= 10: the user signed off the config (an approving answer), and the file is
    still the one that was signed off."""
    outcome = payload.get("outcome")
    if outcome not in SIGNOFF_OUTCOMES:
        return []
    answer = payload.get("answer") or ""
    if not SIGNOFF_RX.match(answer):
        return ["the migration config has no user sign-off: show the written config to the "
                "user, STOP, ask them to approve it, then run 'journal.py config-resolved "
                "--outcome %s --path <config> --answer \"<their answer, verbatim>\"'" % outcome]
    path, digest = payload.get("path"), payload.get("sha256")
    if path and digest:
        if not os.path.isfile(path):
            return ["the signed-off migration config is gone: %s" % path]
        if sha256_file(path) != digest:
            return ["the migration config changed after the user signed it off (%s): show it "
                    "again, ask for a new sign-off and record it with 'journal.py "
                    "config-resolved --answer ...'" % path]
    return []


def inputs_module():
    here = os.path.dirname(os.path.abspath(__file__))
    if here not in sys.path:
        sys.path.insert(0, here)
    import inputs_index  # noqa
    return inputs_index


def inputs_reasons(events, out):
    """Guards >= 8: phase 1 cannot end before the documents were indexed (or the user gave
    none) and every document citation of the analysis files points to a page of the index.
    Returns (reasons, info)."""
    reasons, info = [], {}
    iev = last_event(events, "inputs.indexed")
    if iev is None:
        reasons.append("no inputs.indexed event: run 'bm.py inputs build <docs folders>', then "
                       "'journal.py inputs-indexed' (or 'journal.py inputs-indexed --none' when "
                       "the user gave no documents)")
        return reasons, info
    outcome = iev["payload"].get("outcome")
    info["inputs_indexed"] = outcome
    try:
        ii = inputs_module()
    except Exception as exc:  # a broken module must not hide behind a crash
        return ["the input index module could not be loaded: %s" % exc], info
    if outcome == "none":
        print("WARN: no documents were indexed (the user gave none): every hardware fact must "
              "come from the source config, the code or chipdocs")
    index = ii.load_index(out)
    if outcome == "indexed":
        if index is None:
            reasons.append("the input index recorded in Phase 1 is gone (inputs_index/index.json "
                           "not found in %s): run 'bm.py inputs build' again" % out)
        else:
            for e in index["docs"]:
                if e["status"] == "incomplete":
                    reasons.append("input index: '%s' is not finished (%s): run the same "
                                   "'bm.py inputs build' command again"
                                   % (e["name"], e.get("status_reason")))
                elif e["status"] in ("needs_ocr", "error"):
                    print("WARN: input index: '%s': %s. Facts taken from it are not verified."
                          % (e["name"], e.get("status_reason") or e["status"]))
    files = [os.path.join(out, *rel.split("/")) for rel in INPUTS_CITATION_FILES]
    checked, errors = ii.check_citation_files(out, files)
    info["citations"] = checked
    for err in errors[:MAX_REASONS]:
        reasons.append("citation: " + err)
    if len(errors) > MAX_REASONS:
        reasons.append("citation: ... and %d more (run: bm.py inputs check-citations "
                       "<analysis files>)" % (len(errors) - MAX_REASONS))
    return reasons, info


def inputs_drift(events, out):
    """Warnings (never blocks) when the input index or an indexed file changed since Phase 1
    recorded it."""
    iev = last_event(events, "inputs.indexed")
    if iev is None or iev["payload"].get("outcome") != "indexed":
        return []
    try:
        ii = inputs_module()
    except Exception:
        return []
    index = ii.load_index(out)
    if index is None:
        return ["the input index recorded in Phase 1 is gone; run 'bm.py inputs build' again"]
    warns = []
    if ii.index_sha256(out) != iev["payload"].get("index_sha256"):
        warns.append("the input index changed since Phase 1 recorded it; check the new state "
                     "and run 'journal.py inputs-indexed' again")
    for e in index["docs"]:
        paths = e.get("paths") or []
        if not paths:
            continue
        if not os.path.isfile(paths[0]):
            warns.append("the indexed file is gone: %s" % paths[0])
        elif ii.sha256_file(paths[0]) != e.get("sha256"):
            warns.append("the file changed after it was indexed: %s. Rebuild with 'bm.py inputs "
                         "build' and check the facts that cite it" % paths[0])
        if len(warns) >= 10:
            break
    return warns


def tables_drift(events, out):
    """Warnings (never blocks) when a parsed netlist or BOM changed or is gone since it was
    parsed (guards >= 9)."""
    if run_flags(events)[0] < 9:
        return []
    try:
        it = tables_module()
        idx = it.load_tables(out)
    except Exception:
        return []
    if idx is None:
        return []
    warns = []
    for t in idx.get("tables", []):
        path = t.get("path")
        if not path:
            continue
        if not os.path.isfile(path):
            warns.append("the parsed %s file is gone: %s" % (t.get("kind"), path))
        elif sha256_file(path) != t.get("sha256"):
            warns.append("the %s file changed after it was parsed: %s. Run 'bm.py inputs "
                         "tables build' again and check the facts that cite it"
                         % (t.get("kind"), path))
        if len(warns) >= 10:
            break
    return warns


def validator_reasons(label, argv):
    """Run validate_artifact.py with argv; return a list of failure reasons."""
    if not os.path.isfile(VALIDATOR):
        return ["%s: validate_artifact.py not found (%s)" % (label, VALIDATOR)]
    cmd = [sys.executable, VALIDATOR] + list(argv)
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except Exception as e:  # timeout, OS error
        return ["%s: could not run validate_artifact.py: %s" % (label, e)]
    text = p.stdout.decode("utf-8", "replace")
    if p.returncode == 0:
        return []
    if p.returncode == 3:
        notes = [l.strip() for l in text.splitlines()
                 if l.startswith(("JSONSCHEMA=", "HINT=", "SCHEMA_NOT_FOUND="))]
        return ["%s: the artifact validator could not run (%s)"
                % (label, "; ".join(notes) or "exit 3")]
    errs = [l.strip() for l in text.splitlines() if l.startswith("ERROR[")]
    if not errs:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()
        errs = ["validate_artifact.py exit %d%s" % (p.returncode, (": " + tail[-1]) if tail else "")]
    found = ["%s: %s" % (label, e) for e in errs[:MAX_REASONS]]
    if len(errs) > MAX_REASONS:
        found.append("%s: ... and %d more (run: python validate_artifact.py %s)"
                     % (label, len(errs) - MAX_REASONS, " ".join(argv)))
    return found


def feasibility_verdict(text):
    """The overall verdict word(s) from feasibility.md, or None.

    Accepted: a line that holds the word 'verdict' and one of the upper-case
    verdicts (INFEASIBLE, FEASIBLE WITH MITIGATIONS, FEASIBLE), or such a
    heading followed by the verdict on the next non-blank line.
    """
    lines = text.splitlines()
    for i, line in enumerate(lines):
        if "verdict" not in line.lower():
            continue
        m = VERDICT_RE.search(line)
        if not m:
            for nxt in lines[i + 1:i + 4]:
                if nxt.strip():
                    m = VERDICT_RE.search(nxt)
                    break
        if m:
            return m.group(1).replace("-", " ")
    return None


def missing_named_files(root, names):
    """Names from 'names' that occur nowhere under root (build folders skipped)."""
    left = set(names)
    if os.path.isdir(root):
        for cur, dirs, files in os.walk(root):
            dirs[:] = [d for d in dirs
                       if d not in TREE_SKIP_DIRS
                       and not os.path.exists(os.path.join(cur, d, "CMakeCache.txt"))
                       and not os.path.exists(os.path.join(cur, d, "build.ninja"))]
            left.difference_update(files)
            if not left:
                break
    return [n for n in names if n in left]


def clock_script():
    """Path of pin-clock-config/scripts/clock_check.py, or None."""
    here = os.path.dirname(os.path.abspath(__file__))
    skills_root = os.path.dirname(os.path.dirname(here))
    p = os.path.join(skills_root, "pin-clock-config", "scripts", CLOCK_CHECK)
    return os.path.abspath(p) if os.path.isfile(p) else None


def manifest_has_clock_targets(manifest_text):
    """True when a clock_map entry carries a structured 'target' or 'config'."""
    try:
        data = json.loads(manifest_text)
        entries = data["board_map"]["clock_map"]
    except (ValueError, KeyError, TypeError):
        return False
    if not isinstance(entries, list):
        return False
    for e in entries:
        if isinstance(e, dict) and ("target" in e or "config" in e):
            return True
    return False


def dirs_with_file(root, name):
    """Folders under root that hold a file called name (build folders skipped),
    shallowest first, so a multi-core project gives a stable first choice."""
    found = []
    if os.path.isdir(root):
        for cur, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs
                             if d not in TREE_SKIP_DIRS
                             and not os.path.exists(os.path.join(cur, d, "CMakeCache.txt"))
                             and not os.path.exists(os.path.join(cur, d, "build.ninja")))
            if name in files:
                found.append(cur)
    return sorted(found, key=lambda p: (p.count(os.sep), p))


def clock_reasons(manifest_path, project):
    """Run clock_check.py on the project's clock_config.c; return (reasons, info).

    Only called when the manifest has structured clock targets. The first
    (shallowest) folder holding clock_config.c is checked; the others are
    named in info so a multi-core project is visible in the journal.
    """
    script = clock_script()
    if script is None:
        return (["%s not found (it ships in the pin-clock-config skill); the manifest "
                 "has structured clock targets that cannot be checked" % CLOCK_CHECK], {})
    folders = dirs_with_file(project, "clock_config.c")
    if not folders:
        return [], {}  # the missing file is reported by the caller
    info = {"clock_check_dir": folders[0]}
    if len(folders) > 1:
        info["clock_check_other_dirs"] = folders[1:4]
    cmd = [sys.executable, script, "--config-dir", folders[0], "--manifest", manifest_path]
    try:
        p = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=120)
    except Exception as e:  # timeout, OS error
        return (["clock check: could not run %s: %s" % (CLOCK_CHECK, e)], info)
    text = p.stdout.decode("utf-8", "replace")
    boot = [l.split("=", 1)[1].strip() for l in text.splitlines() if l.startswith("BOOT_CONFIG=")]
    if boot:
        info["clock_boot_config"] = boot[0]
    if p.returncode == 0:
        return [], info
    errs = [l.strip() for l in text.splitlines()
            if l.startswith(("ERROR[", "USAGE_ERROR="))]
    if not errs:
        tail = p.stderr.decode("utf-8", "replace").strip().splitlines()
        errs = ["%s exit %d%s" % (CLOCK_CHECK, p.returncode, (": " + tail[-1]) if tail else "")]
    found = ["clock check (%s): %s" % (folders[0], e) for e in errs[:MAX_REASONS]]
    if len(errs) > MAX_REASONS:
        found.append("clock check: ... and %d more (run: python %s --config-dir %s --manifest %s)"
                     % (len(errs) - MAX_REASONS, script, folders[0], manifest_path))
    return found, info


def row_has_feature(line, fid):
    pat = r"(?<![A-Za-z0-9_.\-])" + re.escape(str(fid)) + r"(?![A-Za-z0-9_.\-])"
    return re.search(pat, line) is not None


def artifact_reasons(events, phase, out):
    """Return (reasons, checked_paths, info) for the artifacts a phase must leave."""
    reasons, checked, info = [], [], {}
    paths = run_paths(events)

    def at(rel):
        return os.path.join(out, *rel.split("/"))

    def source_args():
        src = paths.get("source_project")
        return ["--source-project", src] if src and os.path.isdir(src) else []

    if phase == "1":
        for rel in ("analysis/source_summary.md", "analysis/net_pin_map.json"):
            text = read_text(at(rel))
            if text is None:
                reasons.append("%s not found in %s" % (rel, out))
            elif not text.strip():
                reasons.append("%s is empty" % rel)
            elif rel.endswith(".json"):
                try:
                    json.loads(text)
                    checked.append(at(rel))
                except ValueError as e:
                    reasons.append("%s is not valid JSON: %s" % (rel, e))
            else:
                checked.append(at(rel))
        if run_flags(events)[0] >= 5:
            for rel, kind in (("analysis/feature_inventory.json", "feature_inventory"),
                              ("analysis/hardware_inventory.json", "hardware_inventory")):
                if not os.path.isfile(at(rel)):
                    reasons.append("%s not found in %s (write the Phase 1 inventory, see "
                                   "references/phases/phase_1.md)" % (rel, out))
                else:
                    checked.append(at(rel))
                    extra = ["--require-reliability"] if (
                        run_flags(events)[0] >= 9 and kind == "hardware_inventory") else []
                    reasons.extend(validator_reasons(rel, [kind, at(rel)] + extra))
        if run_flags(events)[0] >= 9 and os.path.isfile(at("analysis/net_pin_map.json")):
            reasons.extend(validator_reasons(
                "analysis/net_pin_map.json",
                ["net_pin_map", at("analysis/net_pin_map.json"), "--require-reliability"]))
        if run_flags(events)[0] >= 8:
            i_reasons, i_info = inputs_reasons(events, out)
            reasons.extend(i_reasons)
            info.update(i_info)
    elif phase == "2":
        text = read_text(at("feasibility.md"))
        if text is None:
            reasons.append("feasibility.md not found in %s" % out)
        else:
            checked.append(at("feasibility.md"))
            verdict = feasibility_verdict(text)
            if verdict:
                info["verdict"] = verdict
            else:
                reasons.append("feasibility.md has no verdict line (write 'Verdict: FEASIBLE', "
                               "'Verdict: FEASIBLE WITH MITIGATIONS' or 'Verdict: INFEASIBLE')")
    elif phase == "3":
        if not os.path.isfile(at("layer_map.json")):
            reasons.append("layer_map.json not found in %s" % out)
        else:
            checked.append(at("layer_map.json"))
            reasons.extend(validator_reasons(
                "layer_map.json", ["layer_map", at("layer_map.json")] + source_args()))
    elif phase == "4":
        missing = [n for n in ("layer_map.json", "migration_manifest.json")
                   if not os.path.isfile(at(n))]
        for n in missing:
            reasons.append("%s not found in %s" % (n, out))
        plan = read_text(at("migration_plan.md"))
        if plan is None:
            reasons.append("migration_plan.md not found in %s" % out)
        elif not plan.strip():
            reasons.append("migration_plan.md is empty")
        else:
            checked.append(at("migration_plan.md"))
        if not missing:
            checked.extend([at("layer_map.json"), at("migration_manifest.json")])
            reasons.extend(validator_reasons(
                "layer_map.json + migration_manifest.json",
                ["all", out] + source_args()))
    elif phase == "6":
        if not os.path.isfile(at("pin_info.json")):
            reasons.append("pin_info.json not found in %s" % out)
        else:
            checked.append(at("pin_info.json"))
            reasons.extend(validator_reasons(
                "pin_info.json", ["pin_info", at("pin_info.json")]))
        project = paths.get("project_dir")
        if not project or not os.path.isdir(project):
            reasons.append("project directory not found (%s); the pin/clock files cannot be "
                           "checked" % project)
        else:
            for name in missing_named_files(project, PIN_CLOCK_FILES):
                reasons.append("%s not found in the project %s (pin-clock-config must drop "
                               "the 4 generated files into it)" % (name, project))
            # Structured clock targets in the manifest (optional): the generated
            # clock_config.c must reach them. Without targets nothing is run.
            manifest_text = read_text(at("migration_manifest.json"))
            if manifest_text is not None and manifest_has_clock_targets(manifest_text):
                checked.append(at("migration_manifest.json"))
                c_reasons, c_info = clock_reasons(at("migration_manifest.json"), project)
                reasons.extend(c_reasons)
                info["clock_check"] = "fail" if c_reasons else "pass"
                info.update(c_info)
            else:
                info["clock_check"] = "skipped (no structured clock targets)"
    elif phase == "7.5":
        report = read_text(at("fidelity_report.md"))
        manifest_text = read_text(at("migration_manifest.json"))
        if report is None:
            reasons.append("fidelity_report.md not found in %s" % out)
        if manifest_text is None:
            reasons.append("migration_manifest.json not found in %s" % out)
        if report is not None and manifest_text is not None:
            checked.extend([at("fidelity_report.md"), at("migration_manifest.json")])
            try:
                feats = (json.loads(manifest_text).get("feature_inventory") or [])
            except (ValueError, AttributeError):
                feats = None
                reasons.append("migration_manifest.json is not a valid manifest object")
            if feats is not None:
                rows = [l for l in report.splitlines() if l.lstrip().startswith("|")]
                info["features"] = len(feats)
                absent = []
                for f in feats:
                    fid = f.get("id") if isinstance(f, dict) else None
                    if fid and not any(row_has_feature(r, fid) for r in rows):
                        absent.append(fid)
                for fid in absent[:MAX_REASONS]:
                    reasons.append("fidelity_report.md has no table row for feature '%s'" % fid)
                if len(absent) > MAX_REASONS:
                    reasons.append("fidelity_report.md: ... and %d more features without a row"
                                   % (len(absent) - MAX_REASONS))
    return reasons, checked, info


def run_artifact_check(j, events, phase):
    """Run the artifact checks for a phase, journal the result, return (reasons, event)."""
    reasons, checked, info = artifact_reasons(events, phase, j.out)
    payload = {"result": "fail" if reasons else "pass", "reasons": reasons[:30]}
    payload.update(info)
    if phase == "4" and run_flags(events)[0] >= 5:
        warns = assumption_warnings(events, j.out, plan_only=True)
        payload["warnings"] = warns[:30]
        for w in warns:
            print("WARN: " + w)
    try:
        payload["artifacts"] = hash_artifacts(j.out, checked)
    except JournalError:
        payload["artifacts"] = {}
    ev = j.append("artifact.check", phase, payload, src="script")
    return reasons, ev


# ----------------------------------------------------------------------------
# phase brief and phase-end checkpoint (guards >= 5 write the checkpoint)
# ----------------------------------------------------------------------------
def latest_assumptions(events):
    """topic -> latest assumption event."""
    latest = {}
    for ev in events:
        if ev["type"] == "assumption":
            latest[ev["payload"]["topic"]] = ev
    return latest


def assumption_warnings(events, out, plan_only=False):
    """Non-blocking warnings about the agent's own defaults. The user approved the
    plan, not the journal: an assumption the plan does not name, or one recorded
    after the plan approval, was never put in front of the user.
    plan_only=True skips the 'after approval' kind (used at phase.end 4)."""
    latest = latest_assumptions(events)
    if not latest:
        return []
    warns = []
    plan = read_text(os.path.join(out, "migration_plan.md"))
    if plan is not None:
        low = plan.lower()
        for topic in sorted(latest):
            t = topic.lower()
            if t not in low and t.replace("_", " ") not in low:
                warns.append("assumption '%s' is not named in migration_plan.md (list each "
                             "default by its topic so the user sees it at the plan gate)" % topic)
    if not plan_only:
        approved = None
        for ev in events:
            if ev["type"] == "gate.approve" and ev["payload"].get("gate") == PLAN_GATE:
                approved = ev
        if approved is not None:
            for topic in sorted(latest):
                if latest[topic]["seq"] > approved["seq"]:
                    warns.append("assumption '%s' was recorded after the plan approval (seq %d): "
                                 "re-present the plan so the user sees it"
                                 % (topic, latest[topic]["seq"]))
    return warns


def short(text, n=120):
    """One ASCII line of at most n characters."""
    t = " ".join(str(text if text is not None else "").split())
    t = t.encode("ascii", "replace").decode("ascii")
    return t if len(t) <= n else t[: n - 3] + "..."


def phase_ref(phase):
    return "references/phases/phase_%s.md" % phase.replace(".", "_")


def last_event(events, etype):
    """The newest event of a type, or None."""
    found = None
    for ev in events:
        if ev["type"] == etype:
            found = ev
    return found


def brief_lines(events, st, out, phase):
    """What a fresh agent needs for one phase, as KEY=VALUE lines plus a few
    plain lines. Read-only; bounded (BRIEF_MAX lines per list)."""
    idx = PHASES.index(phase)

    def in_scope(ev):
        ph = ev.get("phase")
        return ph is None or (ph in PHASES and PHASES.index(ph) <= idx)

    L = []
    gate = gate_reasons(events, phase, out)
    L.append("BRIEF_PHASE=%s" % phase)
    L.append("RUN_ID=%s" % st["run_id"])
    L.append("DEMO_NAME=%s" % st["demo_name"])
    L.append("GUARDS=%d" % run_flags(events)[0])
    L.append("PHASE_STATE=%s" % st["phases"].get(phase, "not_started"))
    L.append("CURRENT_PHASE=%s" % (st["current_phase"] or "none"))
    L.append("NEXT_PHASE=%s" % (st["next_phase"] or "none"))
    cp = st.get("checkpoint")
    L.append("LAST_CHECKPOINT=%s" % (("after_phase_%s seq=%s" % (cp["after_phase"], cp["seq"]))
                                     if cp else "none"))
    L.append("PHASE_REFERENCE=%s" % phase_ref(phase))
    L.append("GATE_CHECK=%s" % ("fail" if gate else "pass"))

    latest = {}
    for ev in events:
        if ev["type"] == "decision" and in_scope(ev):
            latest[ev["payload"]["topic"]] = ev
    topics = sorted(latest)
    L.append("DECISION_COUNT=%d" % len(topics))
    for t in topics[:BRIEF_MAX]:
        L.append("DECISION[%s]=%s" % (short(t, 60), short(latest[t]["payload"].get("answer"))))
    if len(topics) > BRIEF_MAX:
        L.append("DECISIONS_OMITTED=%d" % (len(topics) - BRIEF_MAX))

    amap = {}
    for ev in events:
        if ev["type"] == "assumption" and in_scope(ev):
            amap[ev["payload"]["topic"]] = ev
    atopics = sorted(amap)
    L.append("ASSUMPTION_COUNT=%d" % len(atopics))
    for t in atopics[:BRIEF_MAX]:
        L.append("ASSUMPTION[%s]=%s" % (short(t, 60), short(amap[t]["payload"].get("text"))))
    if len(atopics) > BRIEF_MAX:
        L.append("ASSUMPTIONS_OMITTED=%d" % (len(atopics) - BRIEF_MAX))
    warns = assumption_warnings(events, out)
    L.append("WARN_COUNT=%d" % len(warns))
    for w in warns[:BRIEF_MAX]:
        L.append("WARN: " + short(w, 200))

    for g, a in sorted(st["approvals"].items()):
        L.append("APPROVAL[%s]=%s (%s)" % (g, "VALID" if a["valid"] else "INVALID",
                                          short(a["reason"], 80)))
    for n, m in st["milestones"].items():
        L.append("MILESTONE[%s]=%s" % (short(n, 60), m["status"]))
    hand = sorted(st["handoffs"].items())
    L.append("HANDOFF_COUNT=%d" % len(hand))
    for hid, h in hand[:BRIEF_MAX]:
        L.append("HANDOFF[%s]=%s worker=%s phase=%s mode=%s"
                 % (short(hid, 20), h["status"], short(h["worker"], 40), h["phase"], h["mode"]))
    if len(hand) > BRIEF_MAX:
        L.append("HANDOFFS_OMITTED=%d" % (len(hand) - BRIEF_MAX))

    budget = last_event(events, "debug.budget")
    if budget is not None:
        p = budget["payload"]
        # one budget per milestone: the last event of an earlier milestone is not the
        # budget of the one that is open now
        open_ms = [n for n, m in st["milestones"].items() if m["status"] == "in_progress"]
        if p.get("milestone") and open_ms and p["milestone"] not in open_ms:
            L.append("DEBUG_BUDGET=not_started milestone=%s" % short(open_ms[0], 60))
        else:
            L.append("DEBUG_BUDGET=%s iterations=%s/%s minutes=%s/%s%s%s"
                     % (p.get("result"), p.get("iterations"), p.get("max_iterations"),
                        p.get("minutes"), p.get("max_minutes"),
                        (" reason=" + str(p["reason"])) if p.get("reason") else "",
                        (" milestone=" + short(p["milestone"], 60)) if p.get("milestone") else ""))
    shown = [e for e in events if e["type"] == "disclaimer.shown"]
    L.append("DISCLAIMER_SHOWN=%d%s" % (
        len(shown), (" last_seq=%d" % shown[-1]["seq"]) if shown else ""))
    if run_flags(events)[0] >= 11:
        L.append("DISCLAIMER_ACCEPTED=%s" % ("yes" if disclaimer_accepted(events) else "no"))
    if run_flags(events)[0] >= 6:
        sev = last_event(events, "structure.check")
        if sev is None:
            L.append("STRUCTURE_CHECK=none")
        else:
            p = sev["payload"]
            L.append("STRUCTURE_CHECK=%s scope=%s kept=%s moved=%s replaced=%s dropped=%s "
                     "unmapped=%s" % (p.get("result"), p.get("scope"), p.get("kept"),
                                      p.get("moved"), p.get("replaced"), p.get("dropped"),
                                      p.get("unmapped")))
    if run_flags(events)[0] >= 7:
        cev = last_event(events, "config.resolved")
        if cev is None:
            L.append("CONFIG_RESOLVED=none")
        else:
            p = cev["payload"]
            L.append("CONFIG_RESOLVED=%s path=%s sha256=%s" % (
                p.get("outcome"), p.get("path") or "none", (p.get("sha256") or "none")[:12]))
            if run_flags(events)[0] >= 10 and p.get("outcome") in SIGNOFF_OUTCOMES:
                L.append("CONFIG_SIGNOFF=%s" % (
                    "approved" if not config_signoff_reasons(p) else "missing"))
        sev = last_event(events, "sdk.ready")
        if sev is None:
            L.append("SDK_READY=none")
        else:
            p = sev["payload"]
            L.append("SDK_READY=%s sdk=%s" % (p.get("outcome"), p.get("sdk") or "none"))
    if run_flags(events)[0] >= 13:
        pev = last_event(events, "install.probe")
        L.append("INSTALL_PROBE=%s" % (pev["payload"].get("outcome") if pev else "none"))
    if run_flags(events)[0] >= 8:
        iev = last_event(events, "inputs.indexed")
        if iev is None:
            L.append("INPUTS_INDEXED=none")
        else:
            p = iev["payload"]
            L.append("INPUTS_INDEXED=%s docs=%s pages=%s attention=%s index_sha256=%s" % (
                p.get("outcome"), p.get("docs"), p.get("pages"),
                int(p.get("partial_text") or 0) + int(p.get("needs_ocr") or 0)
                + int(p.get("error") or 0) + int(p.get("incomplete") or 0),
                (p.get("index_sha256") or "none")[:12]))
    if run_flags(events)[0] >= 9:
        try:
            it = tables_module()
            tidx = it.load_tables(out)
            tabs = (tidx or {}).get("tables", [])
            L.append("TABLES=netlist:%d bom:%d pdf:%d" % tuple(
                sum(1 for t in tabs if t.get("kind") == k)
                for k in ("netlist", "bom", "pdf_leads")))
            ufacts, ucur, _ = it.unverified_status(out)
            L.append("UNVERIFIED_COUNT=%d current=%s" % (len(ufacts), "yes" if ucur else "no"))
        except Exception as exc:
            L.append("TABLES=error %s" % exc)
        try:
            L.append(sdk_module().brief_line(out))
        except Exception as exc:
            L.append("SDK_INDEX=error %s" % exc)
    clock = last_event(events, "clock.runtime")
    if clock is not None:
        p = clock["payload"]
        L.append("CLOCK_RUNTIME=%s found_hz=%s wanted_hz=%s"
                 % (p.get("result"), p.get("found_hz"), p.get("wanted_hz")))

    for rel in PHASE_INPUTS.get(phase, ()):
        h = sha256_file(resolve_path(out, rel))
        L.append("INPUT[%s]=%s" % (rel, h[:12] if h else "missing"))
    arts = sorted(st["artifacts"].items())
    L.append("ARTIFACT_COUNT=%d" % len(arts))
    for rel, want in arts[:BRIEF_MAX]:
        have = sha256_file(resolve_path(out, rel))
        L.append("ARTIFACT[%s]=%s %s" % (rel, want[:12],
                                         "missing" if have is None else
                                         ("current" if have == want else "CHANGED")))
    if len(arts) > BRIEF_MAX:
        L.append("ARTIFACTS_OMITTED=%d" % (len(arts) - BRIEF_MAX))

    open_items = []
    if phase not in st["phases"]:
        open_items.extend("cannot start yet: " + r for r in gate)
    elif st["phases"][phase] == "in_progress":
        for e in reversed(events):
            if e["type"] == "artifact.check" and e.get("phase") == phase:
                if e["payload"].get("result") == "fail":
                    open_items.extend("artifact check: " + r
                                      for r in (e["payload"].get("reasons") or [])[:5])
                break
    for g, a in sorted(st["approvals"].items()):
        if not a["valid"]:
            open_items.append("approval '%s' is not valid: %s" % (g, a["reason"]))
    for n, m in st["milestones"].items():
        if m["status"] == "in_progress":
            open_items.append("milestone '%s' is in progress" % n)
    for hid, h in hand:
        if h["status"] == "open":
            open_items.append("hand-off %s (worker %s, phase %s) is open: handoff.py verify or "
                              "abandon it" % (hid, h["worker"], h["phase"]))
    L.append("OPEN_COUNT=%d" % len(open_items))
    for o in open_items[:BRIEF_MAX]:
        L.append("OPEN: " + short(o, 200))

    L.append("")
    L.append("== What to do ==")
    L.append("Read %s and references/critical_rules.md; the other phase files are not needed."
             % phase_ref(phase))
    L.append("Do not re-ask the decisions above (journal.py decision --find TOPIC).")
    if gate and phase not in st["phases"]:
        L.append("Phase %s cannot start yet: clear the OPEN lines first." % phase)
    return L


def write_checkpoint(j, phase):
    """After phase.end / phase.skip (guards >= 5): save the brief for the next
    phase to .boardmig/checkpoint.txt and journal a script-only phase.checkpoint
    event that holds the file hash and the input hashes."""
    events, problems, torn = j.read()
    if problems or torn or phase not in PHASES:
        return None
    st = derive_state(events, j.out)
    i = PHASES.index(phase) + 1
    nxt = PHASES[i] if i < len(PHASES) else None
    lines = brief_lines(events, st, j.out, nxt) if nxt else ["RUN_COMPLETE=1"]
    text = "CHECKPOINT_AFTER_PHASE=%s\nCHECKPOINT_NEXT_PHASE=%s\n%s\n" % (
        phase, nxt or "none", "\n".join(lines))
    path = os.path.join(j.dir, "checkpoint.txt")
    with j.locked():
        tmp = "%s.%d.%s.tmp" % (path, os.getpid(), uuid.uuid4().hex[:8])
        with open(tmp, "w", encoding="utf-8", newline="\n") as f:
            f.write(text)
        os.replace(tmp, path)
        inputs = {}
        for rel in PHASE_INPUTS.get(nxt, ()) if nxt else ():
            h = sha256_file(resolve_path(j.out, rel))
            if h:
                inputs[rel] = h
        ev = j.append("phase.checkpoint", phase,
                      {"after_phase": phase, "next_phase": nxt, "file": ".boardmig/checkpoint.txt",
                       "sha256": sha256_file(path), "inputs": inputs}, src="script")
    return ev


# ----------------------------------------------------------------------------
# command helpers
# ----------------------------------------------------------------------------
def load_payload(args):
    payload = {}
    if getattr(args, "payload_file", None):
        with open(args.payload_file, "r") as f:
            payload.update(json.load(f))
    if getattr(args, "payload", None):
        payload.update(json.loads(args.payload))
    for kv in getattr(args, "kv", None) or []:
        if "=" not in kv:
            raise JournalError("--kv expects key=value, got '%s'" % kv)
        k, v = kv.split("=", 1)
        payload[k] = v
    return payload


def need_journal(args):
    j = Journal(args.out)
    if not j.exists():
        print("JOURNAL=missing")
        print("ERROR: no journal at %s. Run 'journal.py init' first." % j.path, file=sys.stderr)
        sys.exit(3)
    return j


def fail(reasons, code=1):
    for r in reasons:
        print("  - " + r)
    print("RESULT=fail")
    sys.exit(code)


# ----------------------------------------------------------------------------
# commands
# ----------------------------------------------------------------------------
def cmd_init(args):
    j = Journal(args.out)
    with j.locked():  # --force-new moves the journal away: nobody may append meanwhile
        return _cmd_init(args, j)


def _cmd_init(args, j):
    if j.exists():
        if not args.force_new:
            print("JOURNAL=exists")
            print("A journal already exists at %s. Use 'resume' to continue it, or "
                  "--force-new to archive it and start over." % j.path)
            return 6
        stamp = time.strftime("%Y%m%dT%H%M%S")
        os.replace(j.path, j.path + "." + stamp + ".bak")
    demo = args.demo_name or "unnamed"
    run_id = args.run_id or (time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + demo)
    project_dir = args.project_dir or os.path.join(j.out, demo)
    terms = set(t for t in (args.scrub_term or []) if t)
    terms.add(demo)
    if args.source:
        terms.add(os.path.basename(os.path.normpath(args.source)))
    payload = {
        "schema_version": SCHEMA_VERSION,
        "run_id": run_id,
        "demo_name": demo,
        "target_is_evk": args.target_is_evk,
        "skill_version": args.skill_version,
        "guards": args.guards,
        "memory": args.memory != "off",
        "paths": {
            "source_project": args.source, "evk_sdk": args.sdk,
            "config": os.path.abspath(args.config) if args.config else None,
            "project_dir": os.path.abspath(project_dir),
        },
        "fingerprint": environment_fingerprint(args.sdk, args.config),
        "scrub_terms": sorted(t for t in terms if len(t) >= 3),
    }
    ev = j.append("run.init", "0", payload, src="script")
    print("JOURNAL=created")
    print("JOURNAL_PATH=%s" % j.path)
    print("RUN_ID=%s" % run_id)
    print("SDK_FINGERPRINT=%s" % payload["fingerprint"]["sdk"])
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_emit(args):
    j = need_journal(args)
    if args.type not in EMIT_ALLOWED:
        print("ERROR: '%s' cannot be emitted directly. Allowed: %s. Use the dedicated "
              "command for decisions, approvals, builds and milestones."
              % (args.type, ", ".join(EMIT_ALLOWED)), file=sys.stderr)
        return 2
    events, problems, torn = j.read()
    if problems or torn:
        print("ERROR: journal is damaged: %s" % "; ".join(problems or ["torn tail"]),
              file=sys.stderr)
        return 4
    payload = load_payload(args)
    src = "agent"
    if args.type == "phase.start":
        if not args.phase:
            print("ERROR: --phase is required", file=sys.stderr)
            return 2
        reasons = gate_reasons(events, args.phase, j.out)
        if reasons:
            print("GATE=blocked phase=%s" % args.phase)
            fail(reasons)
    elif args.type == "phase.end":
        reasons = end_reasons(events, args.phase, j.out)
        if (run_flags(events)[0] >= 3 and args.phase in ARTIFACT_PHASES
                and phase_marker(events, args.phase) == "start"):
            a_reasons, _ = run_artifact_check(j, events, args.phase)
            reasons = reasons + a_reasons
        if (run_flags(events)[0] >= 6 and args.phase in ("4", "7.5")
                and phase_marker(events, args.phase) == "start"):
            reasons = reasons + structure_gate(j, events, args.phase)
        if (run_flags(events)[0] >= 7 and args.phase == "0"
                and phase_marker(events, args.phase) == "start"):
            reasons = reasons + config_reasons(events)
        if (run_flags(events)[0] >= 13 and args.phase == "0"
                and phase_marker(events, args.phase) == "start"):
            reasons = reasons + install_probe_reasons(events)
        if reasons:
            print("GATE=blocked phase_end=%s" % args.phase)
            fail(reasons)
    elif args.type == "phase.skip":
        if not payload.get("reason"):
            print("ERROR: phase.skip needs --kv reason=...", file=sys.stderr)
            return 2
    if args.artifact:
        try:
            payload["artifacts"] = hash_artifacts(j.out, args.artifact)
        except JournalError as e:
            print("ERROR: %s" % e, file=sys.stderr)
            return 1
        src = "script" if args.type == "artifact.write" else src
    ev = j.append(args.type, args.phase, payload, src=src)
    print("EVENT_SEQ=%d" % ev["seq"])
    print("EVENT_HASH=%s" % ev["hash"])
    if args.type in ("phase.end", "phase.skip") and run_flags(events)[0] >= 5:
        cp = write_checkpoint(j, args.phase)
        if cp:
            print("CHECKPOINT_SEQ=%d" % cp["seq"])
            print("CHECKPOINT_NEXT_PHASE=%s" % (cp["payload"]["next_phase"] or "none"))
    return 0


def cmd_build_result(args):
    j = Journal(args.out)
    if not j.exists():
        return 0  # best effort: the build script must never fail because of this
    payload = {
        "config": args.config, "result": args.result, "rc": args.rc,
        "artifact": args.artifact,
        "artifact_sha256": sha256_file(args.artifact) if args.artifact else None,
        "log": args.log, "log_sha256": sha256_file(args.log) if args.log else None,
        "project": args.project,
        # the tree the build was made from; the quality gates compare it (guards >= 4)
        "project_hash": tree_hash(args.project, skip_links=True) if args.project else None,
    }
    try:
        ev = j.append("build.result", "7", payload, src="script")
    except JournalError as e:
        print("WARN: build result not journaled: %s" % e, file=sys.stderr)
        return 0
    print("JOURNALED_BUILD_SEQ=%d" % ev["seq"])
    return 0


def cmd_decision(args):
    j = need_journal(args)
    events, _, _ = j.read()
    latest = {}
    for ev in events:
        if ev["type"] == "decision":
            latest[ev["payload"]["topic"]] = ev
    if args.list:
        for topic in sorted(latest):
            print("%s = %s" % (topic, latest[topic]["payload"].get("answer")))
        print("DECISION_COUNT=%d" % len(latest))
        return 0
    if args.find:
        ev = latest.get(args.find)
        if not ev:
            print("DECISION_FOUND=0")
            return 1
        print("DECISION_FOUND=1")
        print("DECISION_ANSWER=%s" % ev["payload"].get("answer"))
        print("DECISION_SEQ=%d" % ev["seq"])
        return 0
    if not (args.topic and args.answer):
        print("ERROR: record a decision with --topic and --answer (verbatim user answer)",
              file=sys.stderr)
        return 2
    payload = {"topic": args.topic, "question": args.question,
               "options": args.options.split("|") if args.options else None,
               "answer": args.answer}
    ev = j.append("decision", args.phase, payload, src="agent")
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_assumption(args):
    """Record (or list) a default the agent announced instead of asking."""
    j = need_journal(args)
    events, _, _ = j.read()
    latest = {}
    for ev in events:
        if ev["type"] == "assumption":
            latest[ev["payload"]["topic"]] = ev
    if args.list:
        for topic in sorted(latest):
            print("%s = %s" % (topic, latest[topic]["payload"].get("text")))
        print("ASSUMPTION_COUNT=%d" % len(latest))
        return 0
    if not (args.topic and args.text):
        print("ERROR: record an assumption with --topic and --text", file=sys.stderr)
        return 2
    payload = {"topic": args.topic, "text": args.text, "basis": args.basis}
    ev = j.append("assumption", args.phase, payload, src="agent")
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_brief(args):
    """Print what a fresh agent needs for one phase. Read-only."""
    j = need_journal(args)
    events, problems, torn = j.read()
    if problems or torn:
        print("BRIEF=blocked (journal is damaged: %s)" % "; ".join(problems or ["torn tail"]))
        return 4
    if not any(e["type"] == "run.init" for e in events):
        print("BRIEF=blocked (no run.init)")
        return 4
    st = derive_state(events, j.out)
    phase = args.phase or st["current_phase"] or st["next_phase"]
    if phase is None:
        print("BRIEF=none (the run is complete)")
        return 0
    if phase not in PHASES:
        print("ERROR: unknown phase '%s' (valid: %s)" % (phase, ", ".join(PHASES)),
              file=sys.stderr)
        return 2
    print("BRIEF=ok")
    for line in brief_lines(events, st, j.out, phase):
        print(line)
    return 0


DISCLAIMER_REL = os.path.join("references", "disclaimer.md")


def disclaimer_path():
    here = os.path.dirname(os.path.abspath(__file__))
    return os.path.join(os.path.dirname(here), DISCLAIMER_REL)


def read_disclaimer():
    """The launch disclaimer text (one file, see references/disclaimer.md) and its hash."""
    path = disclaimer_path()
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        raise JournalError("cannot read the disclaimer file %s: %s" % (path, e))
    text = data.decode("utf-8").strip()
    if not text:
        raise JournalError("the disclaimer file %s is empty" % path)
    return text, sha256_bytes(text.encode("utf-8"))


def cmd_disclaimer(args):
    """Print the launch disclaimer and, when a journal exists, record the user's answer.

    The event is written by this script only ('disclaimer.shown' is not in EMIT_ALLOWED),
    so the journal shows that the text was put in front of the user, which wording it was
    and what they answered. Guards >= 11 need --answer (the user's reply, verbatim): an
    approving answer records outcome 'accepted'; anything else records 'declined', prints a
    STOP line and exits 1, and no phase can start until a later accepted answer.
    Without a journal (a brand new run) the text is still printed; nothing is recorded yet.
    """
    text, digest = read_disclaimer()
    print("DISCLAIMER_SHA256=%s" % digest)
    print("DISCLAIMER_TEXT=" + text)
    j = Journal(args.out)
    if not j.exists():
        print("DISCLAIMER_JOURNALED=no (no journal yet; run it again after 'init')")
        return 0
    payload = {"sha256": digest, "host": args.host or "unknown"}
    guards = run_flags(j.read()[0])[0]
    answer = (args.answer or "").strip()
    if guards >= 11 and not answer:
        print("REFUSED: the launch notice needs the user's answer: show the text, ask Continue "
              "or Stop, STOP, then run 'journal.py disclaimer --host <host> --answer "
              "\"<their answer, verbatim>\"'")
        return 2
    if answer:
        payload["answer"] = answer
        payload["outcome"] = "accepted" if CONTINUE_RX.match(answer) else "declined"
    ev = j.append("disclaimer.shown", "0", payload, src="script")
    print("DISCLAIMER_JOURNALED=yes")
    print("EVENT_SEQ=%d" % ev["seq"])
    if payload.get("outcome") == "declined":
        print("STOP: the user did not choose Continue; do nothing further and write no files")
        return 1
    return 0


def provenance_counts(draft_path):
    """How many draft values came from each source: {user, detected, derived, default}."""
    if not draft_path:
        return None
    try:
        with open(draft_path, "r", encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError):
        raise JournalError("cannot read the draft file %s" % draft_path)
    counts = {}
    for text in (doc.get("provenance") or {}).values():
        kind = str(text).split(":", 1)[0].strip() or "other"
        counts[kind] = counts.get(kind, 0) + 1
    return counts


def cmd_config_resolved(args):
    """Record how the migration config was settled (guards >= 7). Script-only event:
    'config.resolved' is not in EMIT_ALLOWED. The file hash is computed here."""
    j = need_journal(args)
    if args.outcome != "declined" and not args.path:
        print("ERROR: --path is required unless the outcome is 'declined'", file=sys.stderr)
        return 2
    events, _, _ = j.read()
    guards = run_flags(events)[0]
    if args.outcome in SIGNOFF_OUTCOMES and (guards >= 10 or args.answer):
        if not args.answer or not SIGNOFF_RX.match(args.answer):
            print("ERROR: --answer must carry the user's verbatim sign-off of the config and "
                  "start with an approving word (approve, accept, yes, ok, confirmed). Show "
                  "the written config, STOP and ask the user first.", file=sys.stderr)
            return 2
    payload = {"outcome": args.outcome, "path": None, "sha256": None}
    if args.answer:
        payload["answer"] = args.answer
    if args.path:
        if not os.path.isfile(args.path):
            print("ERROR: the config file does not exist: %s" % args.path, file=sys.stderr)
            return 2
        payload["path"] = os.path.abspath(args.path)
        payload["sha256"] = sha256_file(args.path)
    counts = provenance_counts(args.draft)
    if counts is not None:
        payload["provenance"] = counts
    ev = j.append("config.resolved", "0", payload, src="script")
    print("CONFIG_RESOLVED=%s" % args.outcome)
    print("CONFIG_SIGNOFF=%s" % ("yes" if args.answer else "none"))
    print("CONFIG_SHA256=%s" % (payload["sha256"] or "none"))
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_sdk_ready(args):
    """Record how the EVK SDK was registered with the MCUXpresso extension (guards >= 7)."""
    j = need_journal(args)
    payload = {"outcome": args.outcome, "sdk": args.sdk or None,
               "registered_as": args.registered_as or None, "note": args.note or None}
    ev = j.append("sdk.ready", "0", payload, src="script")
    print("SDK_READY=%s" % args.outcome)
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_install_probe(args):
    """Record the install probe of Phase 0 Step A0 (guards >= 13). Script-only event:
    'install.probe' is not in EMIT_ALLOWED. --probe-output names a file that holds the output
    of 'bm.py probe'; its hash is recorded so the journal shows which probe the outcome
    belongs to."""
    j = need_journal(args)
    payload = {"outcome": args.outcome, "probe_sha256": None, "note": args.note or None}
    if args.probe_output:
        if not os.path.isfile(args.probe_output):
            print("ERROR: probe output file not found: %s" % args.probe_output, file=sys.stderr)
            return 2
        payload["probe_sha256"] = sha256_file(args.probe_output)
    ev = j.append("install.probe", "0", payload, src="script")
    print("INSTALL_PROBE=%s" % args.outcome)
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_inputs_indexed(args):
    """Record that the user's documents were indexed (guards >= 8). Script-only event:
    'inputs.indexed' is not in EMIT_ALLOWED. The counts and the hash of the index file are
    computed here from inputs_index/index.json."""
    j = need_journal(args)
    ii = inputs_module()
    if args.none:
        payload = {"outcome": "none", "docs": 0, "pages": 0, "index_sha256": None,
                   "note": args.note or "the user gave no documents"}
    else:
        index = ii.load_index(j.out)
        if index is None or not index.get("docs"):
            print("ERROR: there is no input index in %s: run 'bm.py inputs build <docs "
                  "folders>' first (or use --none when the user gave no documents)"
                  % ii.index_root(j.out), file=sys.stderr)
            return 2
        open_docs = [e["name"] for e in index["docs"] if e["status"] == "incomplete"]
        if open_docs:
            print("ERROR: the index is not finished (%s): run the same 'bm.py inputs build' "
                  "command again" % ", ".join(open_docs[:5]), file=sys.stderr)
            return 2
        payload = {"outcome": "indexed", "index_sha256": ii.index_sha256(j.out),
                   "note": args.note or None}
        payload.update(ii.summarize(index))
    ev = j.append("inputs.indexed", "1", payload, src="script")
    print("INPUTS_INDEXED=%s docs=%s pages=%s" % (payload["outcome"], payload["docs"],
                                                  payload["pages"]))
    print("EVENT_SEQ=%d" % ev["seq"])
    return 0


def cmd_approve(args):
    j = need_journal(args)
    events, _, _ = j.read()
    try:
        arts = hash_artifacts(j.out, args.artifact)
    except JournalError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    if args.reject:
        ev = j.append("gate.reject", args.phase,
                      {"gate": args.gate, "answer": args.answer, "note": args.note},
                      src="agent")
        print("EVENT_SEQ=%d" % ev["seq"])
        return 0
    if not args.answer:
        print("ERROR: --answer must carry the user's verbatim confirmation", file=sys.stderr)
        return 2
    if args.gate == PLAN_GATE:
        names = set(os.path.basename(k) for k in arts)
        required = PLAN_GATE_REQUIRED
        if run_flags(events)[0] >= 4:
            required = required + (GUIDELINES_FILE,)
        missing = [n for n in required if n not in names]
        if missing:
            print("ERROR: the plan gate must bind %s (missing: %s)"
                  % (", ".join(required), ", ".join(missing)), file=sys.stderr)
            return 1
        if run_flags(events)[0] >= 9:
            try:
                ufacts, ucur, uwhy = tables_module().unverified_status(j.out)
            except Exception as exc:
                print("ERROR: the table module could not be loaded: %s" % exc, file=sys.stderr)
                return 1
            if ufacts and not ucur:
                print("ERROR: unverified facts: %s (run: bm.py inputs unverified)" % uwhy,
                      file=sys.stderr)
                return 1
            if ufacts and UNVERIFIED_FILE not in names:
                print("ERROR: %d facts rest only on a PDF: show %s to the user and bind it "
                      "with --artifact" % (len(ufacts), UNVERIFIED_FILE), file=sys.stderr)
                return 1
    if args.gate.startswith("milestone:"):
        name = args.gate.split(":", 1)[1]
        ms = milestones_of(events)
        if name not in ms or ms[name]["status"] != "in_progress":
            print("ERROR: milestone '%s' is not in progress" % name, file=sys.stderr)
            return 1
    ev = j.append("gate.approve", args.phase,
                  {"gate": args.gate, "answer": args.answer, "artifacts": arts,
                   "note": args.note}, src="agent")
    print("EVENT_SEQ=%d" % ev["seq"])
    print("APPROVAL_BOUND_ARTIFACTS=%d" % len(arts))
    return 0


def cmd_milestone(args):
    j = need_journal(args)
    events, _, _ = j.read()
    ms = milestones_of(events)
    name = args.name
    if args.action == "start":
        if phase_marker(events, "7") != "start":
            fail(["phase 7 is not in progress (record phase.start --phase 7 first)"])
        open_ones = [n for n, m in ms.items() if m["status"] == "in_progress" and n != name]
        if open_ones:
            fail(["milestone '%s' is still in progress; complete it first" % open_ones[0]])
        if (run_flags(events)[0] >= 12 and name != END_TO_END and END_TO_END in ms
                and ms[END_TO_END]["status"] == "complete"):
            fail(["milestone '%s' is the last milestone and is complete; a new feature "
                  "milestone cannot follow it" % END_TO_END])
        features = [f for f in (args.features or "").split(",") if f]
        ev = j.append("milestone.start", "7", {"name": name, "features": features}, src="agent")
        print("EVENT_SEQ=%d" % ev["seq"])
        return 0
    # complete
    if name not in ms or ms[name]["status"] != "in_progress":
        fail(["milestone '%s' is not in progress" % name])
    start_seq = ms[name]["seq_start"]
    reasons = []
    if args.build != "pass":
        reasons.append("a milestone cannot complete without a passing build (--build pass)")
    else:
        built = any(e["type"] == "build.result" and e["seq"] > start_seq
                    and e["payload"].get("result") == "pass" for e in events)
        if not built:
            reasons.append("no passing build.result journaled since the milestone started "
                           "(run bm.py build)")
    if args.runtime == "fail":
        reasons.append("runtime verification failed; fix at the lowest failing tier")
    reasons.extend(reflection_reasons(events, start_seq, "milestone '%s'" % name))
    reasons.extend(plan_reasons(events, j.out))
    reasons.extend(quality_reasons(events, args.project or run_project(events), start_seq,
                                   "milestone '%s'" % name))
    reasons.extend(deviation_reasons(events, j.out))
    for hid, h in sorted(handoffs_of(events).items()):
        if h["status"] == "open" and h["phase"] == "7":
            reasons.append("hand-off %s (worker %s) is still open: run handoff.py verify --id %s, "
                           "or handoff.py abandon" % (hid, h["worker"], hid))
    signoff = None
    for e in events:
        if (e["type"] == "gate.approve" and e["seq"] > start_seq
                and e["payload"].get("gate") == "milestone:" + name):
            signoff = "approved"
    own_signoff_only = run_flags(events)[0] >= 12 and name == END_TO_END
    if signoff is None and not own_signoff_only and any(
            e["type"] == "decision" and e["payload"].get("topic") == "milestone_signoff_opt_out"
            for e in events):
        signoff = "opted_out"
    if signoff is None:
        reasons.append("no user sign-off recorded for milestone '%s' "
                       "(approve --gate milestone:%s, or record the opt-out decision)"
                       % (name, name))
    if reasons:
        print("MILESTONE=blocked name=%s" % name)
        fail(reasons)
    project = args.project or (events[0]["payload"].get("paths", {}).get("project_dir")
                               if events else None)
    th = tree_hash(project)
    features = [f for f in (args.features or "").split(",") if f]
    ev = j.append("milestone.complete", "7",
                  {"name": name, "build": args.build, "runtime": args.runtime,
                   "signoff": signoff, "tree_hash": th, "features": features},
                  src="agent")
    print("EVENT_SEQ=%d" % ev["seq"])
    print("TREE_HASH=%s" % th)
    return 0


def cmd_gate_check(args):
    j = need_journal(args)
    events, problems, torn = j.read()
    if problems or torn:
        print("GATE_CHECK=fail")
        fail(["journal is damaged: " + "; ".join(problems or ["torn tail"])], code=4)
    reasons = gate_reasons(events, args.phase, j.out)
    print("GATE_CHECK_PHASE=%s" % args.phase)
    if reasons:
        print("GATE_CHECK=fail")
        fail(reasons)
    print("GATE_CHECK=pass")
    return 0


def cmd_artifact_check(args):
    j = need_journal(args)
    events, problems, torn = j.read()
    if problems or torn:
        print("ARTIFACT_CHECK=fail")
        fail(["journal is damaged: " + "; ".join(problems or ["torn tail"])], code=4)
    if args.phase not in PHASES:
        print("ERROR: unknown phase '%s' (valid: %s)" % (args.phase, ", ".join(PHASES)),
              file=sys.stderr)
        return 2
    print("ARTIFACT_CHECK_PHASE=%s" % args.phase)
    if args.phase not in ARTIFACT_PHASES:
        print("ARTIFACT_CHECK=none (no artifact checks are defined for phase %s)" % args.phase)
        return 0
    reasons, ev = run_artifact_check(j, events, args.phase)
    print("EVENT_SEQ=%d" % ev["seq"])
    if reasons:
        print("ARTIFACT_CHECK=fail")
        fail(reasons)
    print("ARTIFACT_CHECK=pass")
    return 0


def cmd_verify(args):
    j = need_journal(args)
    events, problems, torn = j.read()
    print("EVENT_COUNT=%d" % len(events))
    if problems or torn:
        print("CHAIN=broken")
        for p in problems:
            print("  - " + p)
        if torn:
            print("  - torn trailing write detected")
        return 4
    # head check against the last written state
    head = events[-1]["hash"] if events else None
    try:
        with open(j.state_path) as f:
            st = json.load(f)
        if st.get("head_hash") and head != st["head_hash"] and \
                st.get("event_count", 0) > len(events):
            print("CHAIN=truncated (state records %d events, journal has %d)"
                  % (st["event_count"], len(events)))
            return 4
    except (IOError, OSError, ValueError):
        pass
    print("CHAIN=ok")
    print("HEAD_HASH=%s" % head)
    return 0


def cmd_state(args):
    j = need_journal(args)
    st = j.write_state()
    print(json.dumps(st, indent=2, sort_keys=True))
    return 0


def cmd_resume(args):
    j = need_journal(args)
    events, problems, torn = j.read()
    if torn and not problems[1:] and args.repair_tail:
        with j.locked():  # rewrites the journal: nobody may append meanwhile
            events, problems, torn = j.read()
            if torn and not problems[1:]:
                # drop a torn last line, keep everything before it
                with open(j.path, "rb") as f:
                    raw = f.read()
                cut = raw.rfind(b"\n")
                with open(j.path, "wb") as f:
                    f.write(raw[: cut + 1] if cut >= 0 else b"")
                print("REPAIRED_TAIL=1")
                events, problems, torn = j.read()
    if problems or torn:
        print("CHAIN=broken")
        for p in problems:
            print("  - " + p)
        if torn:
            print("  - torn trailing write (re-run with --repair-tail to drop it)")
        print("RESUME=blocked")
        return 4
    init = next((e for e in events if e["type"] == "run.init"), None)
    if not init:
        print("RESUME=blocked (no run.init)")
        return 4
    ip = init["payload"]
    st = j.write_state(events)
    warnings = []

    # environment drift
    new_fp = environment_fingerprint(ip["paths"].get("evk_sdk"), ip["paths"].get("config"))
    drift = fingerprint_drift(ip["fingerprint"], new_fp)

    # project tree reconciliation
    ms = st["milestones"]
    done = [m for m in ms.values() if m["status"] == "complete"]
    last_done = done[-1] if done else None
    open_ms = [n for n, m in ms.items() if m["status"] == "in_progress"]
    cur_tree = tree_hash(ip["paths"].get("project_dir"))
    tree_note = None
    if last_done and last_done.get("tree_hash") and cur_tree != last_done["tree_hash"]:
        if open_ms:
            tree_note = ("project tree differs from the last completed milestone; expected, "
                         "milestone '%s' was in progress. Review its partial work." % open_ms[0])
        else:
            tree_note = ("project tree CHANGED since the last completed milestone with no "
                         "milestone in progress: out-of-band edits. Do not overwrite them "
                         "silently; ask the user.")
            warnings.append(tree_note)

    # stale approvals
    for g, a in sorted(st["approvals"].items()):
        if not a["valid"]:
            warnings.append("approval '%s' is NOT valid: %s" % (g, a["reason"]))

    for hid, h in sorted(st["handoffs"].items()):
        if h["status"] == "open":
            warnings.append("hand-off %s (worker %s, phase %s) is still open: run handoff.py "
                            "verify or abandon it before ending the phase"
                            % (hid, h["worker"], h["phase"]))

    # the migration config changed since Phase 0 recorded it (a warning, never a block)
    cev = last_event(events, "config.resolved")
    if cev is not None and cev["payload"].get("path") and cev["payload"].get("sha256"):
        cpath = cev["payload"]["path"]
        if not os.path.isfile(cpath):
            warnings.append("the migration config recorded in Phase 0 is gone: %s" % cpath)
        elif sha256_file(cpath) != cev["payload"]["sha256"]:
            warnings.append("the migration config changed since Phase 0 recorded it: %s. "
                            "Re-read it and tell the user what differs; do not re-ask what "
                            "is unchanged." % cpath)

    # the input index or an indexed document changed since Phase 1 (a warning, never a block)
    if run_flags(events)[0] >= 8:
        warnings.extend(inputs_drift(events, j.out))
    warnings.extend(tables_drift(events, j.out))
    warnings.extend(sdk_index_drift(events, j.out))

    flashes = [f for f in st["flash"] if f["type"] == "flash.done"]
    ev = j.append("run.resume", None,
                  {"drift": drift, "tree_note": tree_note, "warnings": warnings}, src="script")

    # ---- context pack (bounded) ----
    print("RESUME=ok")
    print("CHAIN=ok events=%d head=%s" % (len(events), st["head_hash"][:12]))
    print("RUN_ID=%s" % st["run_id"])
    print("DEMO_NAME=%s" % st["demo_name"])
    print("")
    print("== Position ==")
    done_phases = [p for p in PHASES if st["phases"].get(p) in ("done", "skipped")]
    print("phases done    : %s" % (", ".join(done_phases) or "none"))
    print("phase in flight: %s" % (st["current_phase"] or "none"))
    print("next phase     : %s" % (st["next_phase"] or "none (run complete)"))
    if st.get("checkpoint"):
        print("last checkpoint: after phase %s (seq %s)"
              % (st["checkpoint"]["after_phase"], st["checkpoint"]["seq"]))
    if ms:
        print("milestones     : " + ", ".join(
            "%s[%s]" % (n, m["status"]) for n, m in ms.items()))
    print("")
    print("== Decisions already made (do NOT re-ask; use 'decision --find TOPIC') ==")
    if st["decisions"]:
        for topic in sorted(st["decisions"]):
            ans = str(st["decisions"][topic]["answer"]).replace("\n", " ")
            print("- %s = %s" % (topic, ans[:160]))
    else:
        print("- none")
    print("")
    print("== Approvals ==")
    if st["approvals"]:
        for g, a in sorted(st["approvals"].items()):
            print("- %s: %s (%s)" % (g, "VALID" if a["valid"] else "INVALID", a["reason"]))
    else:
        print("- none")
    print("")
    print("== Assumptions (the agent's own defaults, not user answers) ==")
    amap = latest_assumptions(events)
    if amap:
        for topic in sorted(amap):
            print("- %s = %s" % (topic, short(amap[topic]["payload"].get("text"), 160)))
        for w in assumption_warnings(events, j.out):
            print("WARN: " + w)
    else:
        print("- none")
    if st["handoffs"]:
        print("")
        print("== Hand-offs (work orders given to workers) ==")
        for hid, h in sorted(st["handoffs"].items()):
            print("- %s: %s worker=%s phase=%s mode=%s"
                  % (hid, h["status"], h["worker"], h["phase"], h["mode"]))
    print("")
    print("== Physical side effects ==")
    if flashes:
        for f in flashes[-5:]:
            print("- flash.done milestone=%s result=%s seq=%d"
                  % (f["milestone"], f["result"], f["seq"]))
        print("RULE: never re-flash on resume without asking the user and reading back "
              "the device state first.")
    else:
        print("- none recorded")
    print("")
    print("== Environment ==")
    if drift:
        for d in drift:
            print("DRIFT: " + d)
        print("Ask the user: continue with drift recorded, or re-run affected steps?")
    else:
        print("no drift since init")
    if tree_note:
        print("TREE: " + tree_note)
    print("")
    print("== Last events ==")
    for e in events[-10:]:
        brief = ""
        p = e["payload"]
        for key in ("name", "topic", "gate", "result", "config"):
            if p.get(key):
                brief = " %s=%s" % (key, p[key])
                break
        print("%4d %s %-18s phase=%s%s" % (e["seq"], e["ts"], e["type"], e["phase"], brief))
    print("")
    print("== Suggested next action ==")
    if st["current_phase"]:
        print("Phase %s was in progress. Re-do its steps (they are idempotent), write any "
              "missing artifacts, then record phase.end." % st["current_phase"])
    elif st["next_phase"]:
        print("Run 'journal.py gate-check --phase %s', then record phase.start." % st["next_phase"])
    else:
        print("The run is complete.")
    focus = st["current_phase"] or st["next_phase"]
    if focus:
        print("Then run 'journal.py brief --phase %s' for the compact context of that phase."
              % focus)
    if warnings:
        print("")
        print("WARNINGS=%d" % len(warnings))
        for w in warnings:
            print("- " + w)
    return 0


# ----------------------------------------------------------------------------
def build_parser():
    ap = argparse.ArgumentParser(description="Board Migrator session journal")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"),
                    help="the ./output directory of the run (default ./output)")
    ap.add_argument("--actor", default=os.environ.get("BOARDMIG_ACTOR", "main"),
                    help="'main' (default) or 'worker:<name>'; a worker may only read, emit "
                         "notes and artifact.write events, and run the checks")
    sub = ap.add_subparsers(dest="cmd")

    p = sub.add_parser("init")
    p.add_argument("--demo-name")
    p.add_argument("--run-id")
    p.add_argument("--source")
    p.add_argument("--sdk")
    p.add_argument("--config")
    p.add_argument("--project-dir")
    p.add_argument("--target-is-evk", type=lambda s: s.lower() in ("1", "true", "yes"),
                   default=None)
    p.add_argument("--skill-version")
    p.add_argument("--memory", choices=["on", "off"], default="off",
                   help="on when the run uses the knowledge repo (default off; "
                        "off disables the memory reflection guards)")
    p.add_argument("--scrub-term", action="append",
                   help="extra customer/project name the memory scrubber must remove")
    p.add_argument("--force-new", action="store_true")
    p.add_argument("--guards", type=int, default=GUARDS_VERSION,
                   choices=range(1, GUARDS_VERSION + 1), help=argparse.SUPPRESS)
    p.set_defaults(fn=cmd_init)

    p = sub.add_parser("emit")
    p.add_argument("--type", required=True)
    p.add_argument("--phase")
    p.add_argument("--payload", help="JSON object")
    p.add_argument("--payload-file")
    p.add_argument("--kv", action="append", help="key=value (repeatable)")
    p.add_argument("--artifact", action="append", help="file to hash (repeatable)")
    p.set_defaults(fn=cmd_emit)

    p = sub.add_parser("build-result")
    p.add_argument("--project")
    p.add_argument("--config")
    p.add_argument("--result", required=True, choices=["pass", "fail"])
    p.add_argument("--rc", type=int, default=None)
    p.add_argument("--artifact")
    p.add_argument("--log")
    p.set_defaults(fn=cmd_build_result)

    p = sub.add_parser("decision")
    p.add_argument("--topic")
    p.add_argument("--question")
    p.add_argument("--options", help="pipe-separated options offered")
    p.add_argument("--answer")
    p.add_argument("--phase")
    p.add_argument("--find")
    p.add_argument("--list", action="store_true")
    p.set_defaults(fn=cmd_decision)

    p = sub.add_parser("assumption")
    p.add_argument("--topic")
    p.add_argument("--text", help="the default taken, in one sentence")
    p.add_argument("--basis", help="document or artifact that justifies it")
    p.add_argument("--phase")
    p.add_argument("--list", action="store_true")
    p.set_defaults(fn=cmd_assumption)

    p = sub.add_parser("brief")
    p.add_argument("--phase", help="default: the phase in flight, else the next one")
    p.set_defaults(fn=cmd_brief)

    p = sub.add_parser("disclaimer")
    p.add_argument("--host", help="the host the agent runs in (claude, copilot, ...)")
    p.add_argument("--answer", help="the user's answer to the launch notice, verbatim "
                   "(Continue or Stop); needed at guards >= 11")
    p.set_defaults(fn=cmd_disclaimer)

    p = sub.add_parser("config-resolved")
    p.add_argument("--outcome", required=True, choices=CONFIG_OUTCOMES)
    p.add_argument("--path", help="the migration config file (not needed when declined)")
    p.add_argument("--draft", help="the draft file; its provenance counts are recorded")
    p.add_argument("--answer", help="the user's sign-off of the written config, verbatim "
                                    "(needed for found, updated and generated)")
    p.set_defaults(fn=cmd_config_resolved)

    p = sub.add_parser("sdk-ready")
    p.add_argument("--outcome", required=True, choices=SDK_OUTCOMES)
    p.add_argument("--sdk", help="the evk_sdk path of the config")
    p.add_argument("--registered-as", help="the repository path the extension reports")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_sdk_ready)

    p = sub.add_parser("install-probe")
    p.add_argument("--outcome", required=True, choices=INSTALL_OUTCOMES)
    p.add_argument("--probe-output", help="a file with the output of 'bm.py probe' (its hash is recorded)")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_install_probe)

    p = sub.add_parser("inputs-indexed")
    p.add_argument("--none", action="store_true",
                   help="the user gave no documents, so nothing was indexed")
    p.add_argument("--note")
    p.set_defaults(fn=cmd_inputs_indexed)

    p = sub.add_parser("approve")
    p.add_argument("--gate", required=True, help="'plan' or 'milestone:<name>'")
    p.add_argument("--answer", help="the user's verbatim confirmation")
    p.add_argument("--artifact", action="append")
    p.add_argument("--phase")
    p.add_argument("--note")
    p.add_argument("--reject", action="store_true")
    p.set_defaults(fn=cmd_approve)

    p = sub.add_parser("milestone")
    p.add_argument("action", choices=["start", "complete"])
    p.add_argument("--name", required=True)
    p.add_argument("--features", help="comma-separated feature ids")
    p.add_argument("--build", default="pass")
    p.add_argument("--runtime", default="not_run", choices=["pass", "fail", "not_run"])
    p.add_argument("--project", help="project dir (default: from run.init)")
    p.set_defaults(fn=cmd_milestone)

    p = sub.add_parser("gate-check")
    p.add_argument("--phase", required=True)
    p.set_defaults(fn=cmd_gate_check)

    p = sub.add_parser("artifact-check")
    p.add_argument("--phase", required=True)
    p.set_defaults(fn=cmd_artifact_check)

    p = sub.add_parser("resume")
    p.add_argument("--repair-tail", action="store_true")
    p.set_defaults(fn=cmd_resume)

    p = sub.add_parser("verify")
    p.set_defaults(fn=cmd_verify)

    p = sub.add_parser("state")
    p.set_defaults(fn=cmd_state)
    return ap


def actor_refusal(args):
    """Why this command may not run as a worker, or None. The main agent can run all."""
    if args.actor == "main":
        return None
    cmd = args.cmd
    if cmd in WORKER_COMMANDS:
        return None
    if cmd == "emit":
        if args.type in WORKER_EMIT_ALLOWED:
            return None
        return "a worker may only emit %s" % ", ".join(WORKER_EMIT_ALLOWED)
    if cmd == "decision" and (args.find or args.list):
        return None
    if cmd == "assumption" and args.list:
        return None
    return "'%s' is reserved for the main agent (a worker returns open_questions instead)" % cmd


def main(argv=None):
    global CURRENT_ACTOR
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    if not ACTOR_RE.match(args.actor):
        print("ERROR: invalid --actor '%s' (expected 'main' or 'worker:<name>')" % args.actor,
              file=sys.stderr)
        return 2
    why = actor_refusal(args)
    if why:
        print("ACTOR=%s" % args.actor)
        print("REFUSED: %s" % why)
        return 5
    CURRENT_ACTOR = args.actor
    try:
        return args.fn(args)
    except JournalError as e:
        print("ERROR: %s" % e, file=sys.stderr)
        return 1
    finally:
        CURRENT_ACTOR = None


if __name__ == "__main__":
    sys.exit(main())
