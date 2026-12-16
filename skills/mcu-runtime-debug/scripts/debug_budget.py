#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""debug_budget.py - the debug budget of mcu-runtime-debug, kept on disk.

The budget bounds a flash / reset / triage / rebuild loop so that it cannot
spin forever. It used to live in the agent's head; this script keeps it in a
state file (`<dir>/budget.json`, default ./output/debug) so that a new session
reads the same answer, and journals each iteration when a board-migrator
journal exists.

The limits (the same as in SKILL.md; the defaults can be changed with the
options of `start`, and a board-migrator run takes them from the `debug` block
of its migration config):
  max_iterations   5   one flash/reset/triage/rebuild cycle is one iteration;
                       the 5th failed iteration stops the loop.
  max_minutes      15  checked at the top of each iteration. The clock starts
                       at the FIRST FLASH (`flash` command), not at `start`,
                       so the time spent on the build and on reading the
                       sources is not counted.
  no_progress      two iterations in a row with the same signature (the
                       faulting PC or symbol AND the same last serial line).

One budget per milestone: `--milestone NAME` keeps the state in
`<dir>/budget.<NAME>.json`, so a new milestone starts with a fresh budget and
an old stop does not carry over. Without `--milestone` the state is
`<dir>/budget.json` as before.

A stop is written to the state file first. After a stop `check` and
`iteration` keep answering "stop" until `start --force-new` (which needs a
user decision in the skill text).

Usage:
  debug_budget.py [--dir DIR] [--out OUT] <command> [--milestone NAME] [args]

  start      [--max-iterations N] [--max-minutes N] [--force-new]
  flash      (the first one starts the clock; later ones change nothing)
  iteration  --pc ADDR_OR_SYMBOL --serial-tail TEXT [--note TEXT]
  check      (top of an iteration)
  status     (read only)
  summary    (write <dir>/debug_summary.md, or debug_summary.<NAME>.md)

If `iteration` is called before any `flash`, the clock starts then.

Output: KEY=VALUE lines: BUDGET=continue|stop, REASON=, MILESTONE=,
CLOCK=not_started|running, ITERATIONS_USED=, ITERATIONS_MAX=, MINUTES_USED=,
MINUTES_MAX=, LAST_SIGNATURE=.
Exit codes: 0 continue (or ok), 1 stop, 2 usage or no state file.

The journal is best effort: it is found as the sibling skill folder
(../../board-migrator/scripts of this file); without it nothing is journaled.
Standard library only. Python 3.8+.
"""

import argparse
import datetime
import hashlib
import json
import os
import re
import sys

STATE_NAME = "budget.json"
SUMMARY_NAME = "debug_summary.md"
DEFAULT_MAX_ITERATIONS = 5
DEFAULT_MAX_MINUTES = 15
TS_FORMAT = "%Y-%m-%dT%H:%M:%SZ"
SIGNATURE_MAX = 200
TAIL_MAX = 300


# ----------------------------------------------------------------- helpers
def utc_now():
    return datetime.datetime.now(datetime.timezone.utc).replace(microsecond=0)


def parse_ts(text):
    return datetime.datetime.strptime(text, TS_FORMAT).replace(tzinfo=datetime.timezone.utc)


def fmt_ts(moment):
    return moment.strftime(TS_FORMAT)


def ascii_text(text, limit):
    """One ASCII line of at most `limit` characters."""
    one = " ".join(str(text if text is not None else "").split())
    one = one.encode("ascii", "replace").decode("ascii")
    return one if len(one) <= limit else one[: limit - 3] + "..."


def norm_pc(text):
    """'0x00009864' and '0x9864' are the same place; a symbol is kept as written."""
    raw = str(text).strip()
    if re.match(r"^0[xX][0-9a-fA-F]+$", raw):
        return "0x%08x" % int(raw, 16)
    return raw.lower()


def signature_of(pc, serial_tail):
    """Text that names a failure: the place it happened and the last console line."""
    last_line = ""
    for line in str(serial_tail or "").splitlines():
        if line.strip():
            last_line = line
    return ascii_text("pc=%s | last=%s" % (norm_pc(pc), last_line.strip().lower()),
                      SIGNATURE_MAX)


def short_hash(text):
    return hashlib.sha256(text.encode("ascii", "replace")).hexdigest()[:16]


def safe_name(milestone):
    """A milestone name as a file-name part: letters, digits, '_' and '-' only."""
    return re.sub(r"[^A-Za-z0-9_-]", "_", str(milestone or "").strip())[:60]


def state_path(directory, milestone=None):
    """budget.json, or budget.<milestone>.json when a milestone is named."""
    if milestone:
        return os.path.join(directory, "budget.%s.json" % safe_name(milestone))
    return os.path.join(directory, STATE_NAME)


def load_state(directory, milestone=None):
    try:
        with open(state_path(directory, milestone), "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (IOError, OSError, ValueError):
        return None
    return data if isinstance(data, dict) and "iterations" in data else None


def save_state(directory, state):
    os.makedirs(directory, exist_ok=True)
    path = state_path(directory, state.get("milestone"))
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        json.dump(state, fh, indent=2, sort_keys=True)
        fh.write("\n")
    os.replace(tmp, path)


def clock_running(state):
    """The clock starts at the first flash; a state without a start time has not flashed."""
    return bool(state.get("started"))


def minutes_used(state, now):
    if not clock_running(state):
        return 0.0
    return max(0.0, (now - parse_ts(state["started"])).total_seconds() / 60.0)


def evaluate(state, now):
    """Return the list of stop reasons (empty = continue)."""
    reasons = []
    if len(state["iterations"]) >= state["max_iterations"]:
        reasons.append("max_iterations")
    if minutes_used(state, now) >= state["max_minutes"]:
        reasons.append("wall_clock")
    its = state["iterations"]
    if len(its) >= 2 and its[-1]["signature"] == its[-2]["signature"]:
        reasons.append("no_progress")
    return reasons


# ----------------------------------------------------------------- journal
def find_journal_module():
    """journal.py of the sibling board-migrator skill, or None."""
    here = os.path.dirname(os.path.abspath(__file__))
    scripts = os.path.normpath(os.path.join(here, "..", "..", "board-migrator", "scripts"))
    if not os.path.isfile(os.path.join(scripts, "journal.py")):
        return None
    if scripts not in sys.path:
        sys.path.insert(0, scripts)
    try:
        import journal  # noqa
    except Exception:
        return None
    return journal


def journal_event(out, payload):
    """Record a script-only debug.budget event when a journal exists. Never raises."""
    try:
        module = find_journal_module()
        if module is None:
            return False
        jr = module.Journal(out)
        if not jr.exists():
            return False
        jr.append("debug.budget", "7", payload, src="script")
        return True
    except Exception as exc:  # bookkeeping must never break the debug loop
        print("WARN: debug.budget not journaled: %s" % exc, file=sys.stderr)
        return False


def event_payload(state, now, result, reason):
    last = state["iterations"][-1] if state["iterations"] else None
    return {
        "result": result,
        "reason": reason,
        "iterations": len(state["iterations"]),
        "max_iterations": state["max_iterations"],
        "minutes": round(minutes_used(state, now), 1),
        "max_minutes": state["max_minutes"],
        "signature": short_hash(last["signature"]) if last else None,
        "started": state.get("started"),
        "milestone": state.get("milestone"),
    }


# ---------------------------------------------------------------- printing
def print_status(state, now, reasons=None):
    stopped = state.get("stopped")
    stop = bool(stopped)
    print("BUDGET=%s" % ("stop" if stop else "continue"))
    if stop:
        print("REASON=%s" % ",".join(stopped.get("all") or [stopped.get("reason", "")]))
    if state.get("milestone"):
        print("MILESTONE=%s" % state["milestone"])
    print("CLOCK=%s" % ("running" if clock_running(state) else "not_started"))
    print("ITERATIONS_USED=%d" % len(state["iterations"]))
    print("ITERATIONS_MAX=%d" % state["max_iterations"])
    print("MINUTES_USED=%.1f" % minutes_used(state, now))
    print("MINUTES_MAX=%g" % state["max_minutes"])
    if state["iterations"]:
        print("LAST_SIGNATURE=%s" % state["iterations"][-1]["signature"])
    if stop:
        print("NEXT=STOP: run 'debug_budget.py summary', hand back to the user, do not start "
              "another iteration")


def stop_and_save(directory, out, state, now, reasons):
    """Write a new stop into the state file, then journal it. Returns True if new."""
    if state.get("stopped"):
        return False
    state["stopped"] = {"reason": reasons[0], "all": reasons, "ts": fmt_ts(now)}
    save_state(directory, state)
    journal_event(out, event_payload(state, now, "stop", ",".join(reasons)))
    return True


# ---------------------------------------------------------------- commands
def need_state(directory, milestone=None):
    state = load_state(directory, milestone)
    if state is None:
        print("ERROR: no budget state at %s (run 'debug_budget.py start%s' first)"
              % (state_path(directory, milestone),
                 (" --milestone " + milestone) if milestone else ""), file=sys.stderr)
        return None
    return state


def start_clock(state, now):
    """Start the wall clock if it is not running. True when this call started it."""
    if clock_running(state):
        return False
    state["started"] = fmt_ts(now)
    return True


def cmd_start(args, now):
    directory = args.dir
    existing = load_state(directory, args.milestone)
    if existing is not None and not args.force_new:
        print("BUDGET_STATE=existing")
        print_status(existing, now)
        return 1 if existing.get("stopped") else 0
    if existing is not None:
        stamp = now.strftime("%Y%m%dT%H%M%S")
        path = state_path(directory, args.milestone)
        os.replace(path, "%s.%s.bak" % (path, stamp))
    # The clock is NOT started here: it starts at the first flash (see cmd_flash).
    state = {
        "schema": 2,
        "created": fmt_ts(now),
        "started": None,
        "milestone": args.milestone or None,
        "max_iterations": args.max_iterations,
        "max_minutes": args.max_minutes,
        "iterations": [],
        "stopped": None,
    }
    save_state(directory, state)
    print("BUDGET_STATE=created")
    print_status(state, now)
    return 0


def cmd_flash(args, now):
    """Call this right before each flash. The first call starts the wall clock."""
    state = need_state(args.dir, args.milestone)
    if state is None:
        return 2
    if state.get("stopped"):
        print_status(state, now)
        return 1
    began = start_clock(state, now)
    if began:
        save_state(args.dir, state)
        journal_event(args.out, event_payload(state, now, "continue", ""))
    print("FLASH_CLOCK=%s" % ("started" if began else "already_running"))
    print_status(state, now)
    return 0


def cmd_iteration(args, now):
    state = need_state(args.dir, args.milestone)
    if state is None:
        return 2
    if state.get("stopped"):
        print_status(state, now)
        return 1
    start_clock(state, now)  # an iteration without a flash call: the clock starts now
    sig = signature_of(args.pc, args.serial_tail)
    state["iterations"].append({
        "n": len(state["iterations"]) + 1,
        "ts": fmt_ts(now),
        "pc": ascii_text(norm_pc(args.pc), 80),
        "signature": sig,
        "serial_tail": ascii_text(args.serial_tail, TAIL_MAX),
        "note": ascii_text(args.note or "", TAIL_MAX),
    })
    reasons = evaluate(state, now)
    if reasons:
        stop_and_save(args.dir, args.out, state, now, reasons)
    else:
        save_state(args.dir, state)
        journal_event(args.out, event_payload(state, now, "continue", ""))
    print_status(state, now)
    return 1 if state.get("stopped") else 0


def cmd_check(args, now):
    state = need_state(args.dir, args.milestone)
    if state is None:
        return 2
    if not state.get("stopped"):
        reasons = evaluate(state, now)
        if reasons:
            stop_and_save(args.dir, args.out, state, now, reasons)
    print_status(state, now)
    return 1 if state.get("stopped") else 0


def cmd_status(args, now):
    state = need_state(args.dir, args.milestone)
    if state is None:
        return 2
    print_status(state, now)
    return 1 if state.get("stopped") else 0


def summary_text(state, now):
    stopped = state.get("stopped")
    lines = ["# Debug summary", "",
             "Written by debug_budget.py from `%s`." % os.path.basename(
                 state_path("", state.get("milestone"))), "",
             "- Milestone: %s" % (state.get("milestone") or "(none)"),
             "- Clock started (first flash): %s" % (state.get("started") or "not started"),
             "- Iterations used: %d of %d" % (len(state["iterations"]), state["max_iterations"]),
             "- Minutes used: %.1f of %g" % (minutes_used(state, now), state["max_minutes"]),
             "- Result: %s" % ("STOPPED (%s) at %s" % (",".join(stopped.get("all") or []),
                                                       stopped["ts"]) if stopped
                               else "within budget")]
    if state["iterations"]:
        lines += ["", "## Iterations", "", "| n | time | pc | note |", "|---|---|---|---|"]
        for it in state["iterations"]:
            lines.append("| %d | %s | %s | %s |" % (
                it["n"], it["ts"], it["pc"].replace("|", "/"), it["note"].replace("|", "/")))
        last = state["iterations"][-1]
        lines += ["", "## Last failure", "", "- Signature: `%s`" % last["signature"],
                  "- Last serial text: `%s`" % last["serial_tail"].replace("`", "'")]
    return "\n".join(lines) + "\n"


def cmd_summary(args, now):
    state = need_state(args.dir, args.milestone)
    if state is None:
        return 2
    name = SUMMARY_NAME
    if args.milestone:
        name = "debug_summary.%s.md" % safe_name(args.milestone)
    path = os.path.join(args.dir, name)
    tmp = "%s.%d.tmp" % (path, os.getpid())
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(summary_text(state, now))
    os.replace(tmp, path)
    print("SUMMARY=%s" % path)
    return 0


# -------------------------------------------------------------------- main
def build_parser():
    ap = argparse.ArgumentParser(description="Debug budget of mcu-runtime-debug")
    ap.add_argument("--out", default=os.environ.get("BOARDMIG_OUT", "./output"),
                    help="the ./output folder of the run (for the journal; default ./output)")
    ap.add_argument("--dir", default=None,
                    help="folder of the state file (default <out>/debug)")
    ap.add_argument("--now", default=None, help=argparse.SUPPRESS)  # tests: UTC time
    sub = ap.add_subparsers(dest="cmd")

    def milestone_option(parser):
        parser.add_argument("--milestone", default=None,
                            help="keep a budget of its own for this milestone "
                                 "(<dir>/budget.<name>.json)")

    p = sub.add_parser("start")
    p.add_argument("--max-iterations", type=int, default=DEFAULT_MAX_ITERATIONS)
    p.add_argument("--max-minutes", type=float, default=DEFAULT_MAX_MINUTES)
    p.add_argument("--force-new", action="store_true")
    milestone_option(p)
    p.set_defaults(fn=cmd_start)

    p = sub.add_parser("flash", help="call before each flash; the first call starts the clock")
    milestone_option(p)
    p.set_defaults(fn=cmd_flash)

    p = sub.add_parser("iteration")
    p.add_argument("--pc", required=True, help="faulting PC (hex) or symbol; 'none' if no fault")
    p.add_argument("--serial-tail", default="", help="the last text seen on the console")
    p.add_argument("--note", default="")
    milestone_option(p)
    p.set_defaults(fn=cmd_iteration)

    for name, fn in (("check", cmd_check), ("status", cmd_status), ("summary", cmd_summary)):
        p = sub.add_parser(name)
        milestone_option(p)
        p.set_defaults(fn=fn)
    return ap


def main(argv=None):
    ap = build_parser()
    args = ap.parse_args(argv)
    if not getattr(args, "fn", None):
        ap.print_help()
        return 2
    if args.dir is None:
        args.dir = os.path.join(args.out, "debug")
    if getattr(args, "max_iterations", 1) < 1 or getattr(args, "max_minutes", 1) <= 0:
        print("ERROR: --max-iterations and --max-minutes must be greater than 0", file=sys.stderr)
        return 2
    try:
        now = parse_ts(args.now) if args.now else utc_now()
    except ValueError:
        print("ERROR: --now must look like 2026-12-02T10:00:00Z", file=sys.stderr)
        return 2
    return args.fn(args, now)


if __name__ == "__main__":
    sys.exit(main())
