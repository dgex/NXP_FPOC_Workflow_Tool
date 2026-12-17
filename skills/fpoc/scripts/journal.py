#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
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
PHASES = ["0", "1", "2", "3", "4", "5", "6", "6.5", "7", "7.5", "8", "9"]
LINK_DIR_NAMES = ("__repo__",)  # the link to the read-only EVK SDK of a freestanding project
ACTOR_RE = re.compile(r"^(main|worker:[a-z][a-z0-9_-]{1,30})$")
CURRENT_ACTOR = None  # set by main() for the length of one command
LOCK_TRIES = 200  # times 0.1 s
READ_RETRIES = 40  # times 0.05 s, only while another process holds the lock
STATE_REPLACE_TRIES = 8
TREE_EXTS = (
    ".c", ".h", ".s", ".S", ".cpp", ".hpp", ".cmake", ".txt", ".json", ".yml",
    ".yaml", ".ld", ".icf", ".cfg", ".mex", ".xml", ".conf", ".bat",
    ".sh", ".py",
)
TREE_NAMES = ("CMakeLists.txt", "Kconfig", "prj.conf")
TREE_SKIP_DIRS = (".git", ".fpoc", "__pycache__", ".vscode", ".idea")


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
    FPOC writes; milestone.complete keeps the older default so the hashes of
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


class Journal(object):
    def __init__(self, out, actor=None):
        self.out = os.path.abspath(out)
        self.dir = os.path.join(self.out, ".fpoc")
        self.path = os.path.join(self.dir, "journal.jsonl")
        self.lock_path = os.path.join(self.dir, "journal.lock")
        self.state_path = os.path.join(self.dir, "run_state.json")
        self.actor = actor or CURRENT_ACTOR or os.environ.get("FPOC_ACTOR") or "main"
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
                    if time.time() - os.path.getmtime(self.lock_path) > (3600 if self.lock_path.endswith(".workflow") else 30):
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


def completed(events):
    phases = {}
    for event in events:
        if event['type'] == 'phase.end':
            phases[event['phase']] = event['payload']
        elif event['type'] == 'reopen':
            for phase in PHASES[PHASES.index(event['phase']):]:
                phases.pop(phase, None)
    return phases


def milestones_of(events):
    done = completed(events)
    if done.get('7.5', {}).get('validation') != 'verified':
        return {}
    return {'end_to_end': dict(status='complete', build='pass', runtime='pass',
                               signoff=done['7.5'].get('approval'))}


def run_paths(events):
    for event in reversed(events):
        if event['type'] == 'run.init':
            return event['payload']
    return {}


def derive_state(events, out):
    done = completed(events)
    # Preserve already accepted legacy firmware until phase 7 is reopened.
    remaining = [p for p in PHASES if p not in done and not (p == '6.5' and '7' in done)]
    return dict(next_phase=next(iter(remaining), 'complete'),
                bringup=done.get('6.5', {}).get('bringup', 'unrecorded'),
                completed=list(done), paths=run_paths(events),
                validation=done.get('7.5', {}).get('validation', 'pending'))


if __name__ == '__main__':
    parser = argparse.ArgumentParser()
    parser.add_argument('--out', default='output')
    sub = parser.add_subparsers(dest='action', required=True)
    build = sub.add_parser('build-result')
    for option in ('project', 'config', 'result', 'rc', 'artifact', 'log'):
        build.add_argument('--' + option, required=True)
    for name in ('decision', 'assumption'):
        cmd = sub.add_parser(name)
        for option in ('topic', 'question', 'answer'):
            cmd.add_argument('--' + option, required=True)
    args = parser.parse_args()
    record = vars(args).copy()
    if args.action == 'build-result':
        record.update(project_hash=tree_hash(args.project, True),
                      artifact_hash=sha256_file(args.artifact), log_hash=sha256_file(args.log))
    Journal(args.out).append(args.action.replace('-', '.'), payload=record, src='script')
