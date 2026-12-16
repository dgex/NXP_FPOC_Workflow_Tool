#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# Serial (VCOM) debug-console PRODUCER/CONSUMER for the fpoc-runtime-debug skill.
#
# Most NXP SDK examples route PRINTF / the debug console over the onboard
# debug-probe virtual COM port (J-Link OB / MCU-Link / LPC-Link2), not RTT. A
# single board commonly enumerates MULTIPLE VCOM ports (a debug-probe CDC pair,
# a second core's console, a separate app UART), and you cannot always tell up
# front which one carries the log - so the producer monitors ALL candidate
# probe VCOMs at once, each on its own thread.
#
# PRODUCER / CONSUMER DESIGN (why this exists). Reading a serial port and
# consuming that output are split into separate processes so the agent NEVER
# blocks on, and never loses, serial data:
#   * PRODUCER (`produce`): one long-lived, self-detached process opens the
#     port(s) and CONTINUOUSLY APPENDS every line to a single capture file
#     (the buffer). The buffer is APPEND-ONLY - it is NEVER truncated - so no
#     byte is ever lost to a clear/reopen race. It also maintains a small JSON
#     status file (ports, baud, byte/line counts, last-activity, pid).
#   * CONSUMER (`read` / `wait`): short-lived commands the agent runs. They read
#     the buffer FILE (never the port) from a saved CURSOR (a byte offset in a
#     cursor file), print only what is new since last time, then advance the
#     cursor. `read` returns immediately; `wait` blocks only until new/matching
#     output appears or a timeout, then returns.
#   * `mark` snaps the cursor to the current end of the buffer ("discard to
#     now") - the zero-cost, loss-free replacement for truncating between a
#     flash/reset. Full history stays on disk.
#   * `stop` terminates the producer (from its pid file) and frees the port(s).
#
# The producer SELF-DETACHES (OS-correct: setsid-equivalent on POSIX,
# DETACHED_PROCESS on Windows) so the launching shell/agent never inherits its
# never-closing stdout pipe (which would hang the launch command). The caller
# runs ONE ordinary foreground command and it returns in well under a second.
#
# Baud is auto-detected from the firmware source when --baud is omitted: pass
# --source-dir <example/build dir> and the producer greps board/source files
# for the console baud (BOARD_DEBUG_UART_BAUDRATE, DbgConsole_Init(...), or a
# #define ...BAUD... <n>). If nothing is found it warns and falls back to
# 115200. An explicit --baud always wins.
#
# The producer is bounded so it cannot linger holding the COM port if teardown
# is skipped: --seconds <N> (hard wall-clock cap) and --max-idle <N> (exit if
# no bytes arrive on any port for N seconds; a `mark` does NOT reset it).
#
# Usage (subcommands):
#   python serial_console.py list
#   # PRODUCER - self-detaches, returns immediately:
#   python serial_console.py produce --dir ./output/<demo>/debug \
#       --source-dir <example/build dir> --seconds 1200 --max-idle 300
#   # is the producer up / are ports open / is the board silent?
#   python serial_console.py status --dir ./output/<demo>/debug
#   # discard everything so far (before a flash/reset) - loss-free, no truncate:
#   python serial_console.py mark --dir ./output/<demo>/debug
#   # CONSUMER - return new lines since the cursor, immediately:
#   python serial_console.py read --dir ./output/<demo>/debug
#   # CONSUMER - block until new/matching output (bounded), then return:
#   python serial_console.py wait --dir ./output/<demo>/debug \
#       --pattern "hello world" --timeout 90
#   # teardown - stop the producer, free the port(s):
#   python serial_console.py stop --dir ./output/<demo>/debug
#
# All subcommands share --dir, the debug directory that holds the buffer and
# sidecar files:
#   serial_console.log             the append-only buffer (the capture)
#   serial_console.log.<PORT>.log  optional per-port buffers (--per-port-logs)
#   serial_status.json             producer status (ports, baud, counts, pid)
#   serial.cursor                  consumer read offset into the buffer
#   serial.pid                     producer PID (for stop)
#   serial_stdout.log              the detached producer's own stdout/stderr
# Requires pyserial: pip install pyserial

import argparse
import json
import os
import re
import sys
import threading
import time

DEFAULT_BAUD = 115200
DEFAULT_OPEN_TIMEOUT = 10.0
DEFAULT_WAIT_TIMEOUT = 90.0

# Fixed filenames inside the shared --dir.
BUFFER_NAME = "serial_console.log"
STATUS_NAME = "serial_status.json"
CURSOR_NAME = "serial.cursor"
PID_NAME = "serial.pid"
STDOUT_NAME = "serial_stdout.log"

# Shared last-activity timestamp (seconds since epoch) updated by every reader
# thread when it receives bytes, so the producer loop can enforce --max-idle. A
# one-element list is used as a mutable box guarded by _print_lock.
_last_activity = [0.0]
# Running totals for the status file, also guarded by _print_lock.
_counts = {"bytes": 0, "lines": 0}

# Plausible UART console baud rates. The lowest-priority fallback pattern is
# broad, so any candidate it produces is validated against this set to reject
# false positives (array sizes, register values, timeouts, etc. that happen to
# sit near the word "baud"). The high-priority NXP-specific patterns are trusted
# as-is because their surrounding context is unambiguous.
_PLAUSIBLE_BAUDS = frozenset((
    1200, 2400, 4800, 9600, 14400, 19200, 28800, 38400, 57600,
    115200, 230400, 460800, 500000, 921600, 1000000, 1500000, 2000000,
))

# Regexes tried in priority order against each scanned file. Index >= _BROAD_FROM
# is treated as a low-confidence guess and must pass the _PLAUSIBLE_BAUDS check.
_BAUD_PATTERNS = (
    re.compile(r"BOARD_DEBUG_UART_BAUDRATE\s+(\d{3,7})"),
    re.compile(r"DbgConsole_Init\s*\([^;]*?,\s*(\d{3,7})[uUlL]*\s*,"),
    re.compile(r"#define\s+\w*BAUD\w*\s+(\d{3,7})"),
    re.compile(r"\bBAUD(?:RATE)?\b\s*[=:]\s*(\d{3,7})"),
)
_BROAD_FROM = 3  # patterns at/after this index are low-confidence

_print_lock = threading.Lock()

def detect_baud(source_dir):
    """Grep source_dir for the debug-console baud. Return int or None.

    Walks the tree, reads C/C++ files, and returns the first match by pattern
    priority. Low-confidence (broad) matches are only accepted if they are a
    plausible baud rate, so noise near the word "baud" cannot win. Returns None
    if source_dir is missing or nothing matches.
    """
    if not source_dir or not os.path.isdir(source_dir):
        return None
    hits_by_priority = [None] * len(_BAUD_PATTERNS)
    for root, _dirs, files in os.walk(source_dir):
        for name in files:
            if not name.lower().endswith((".c", ".h", ".cpp", ".hpp")):
                continue
            path = os.path.join(root, name)
            try:
                with open(path, "r", encoding="utf-8", errors="ignore") as fh:
                    text = fh.read()
            except OSError:
                continue
            for i, pat in enumerate(_BAUD_PATTERNS):
                if hits_by_priority[i] is None:
                    m = pat.search(text)
                    if m:
                        val = int(m.group(1))
                        # Reject implausible values from the broad fallback.
                        if i >= _BROAD_FROM and val not in _PLAUSIBLE_BAUDS:
                            continue
                        hits_by_priority[i] = val
        # Early out if the top-priority pattern already matched.
        if hits_by_priority[0] is not None:
            break
    for val in hits_by_priority:
        if val:
            return val
    return None


# ---------------------------------------------------------------------------
# Shared-directory paths and the small sidecar files (status / cursor / pid).
# ---------------------------------------------------------------------------

def _paths(debug_dir):
    """Return the canonical file paths inside the shared debug directory."""
    return {
        "buffer": os.path.join(debug_dir, BUFFER_NAME),
        "status": os.path.join(debug_dir, STATUS_NAME),
        "cursor": os.path.join(debug_dir, CURSOR_NAME),
        "pid": os.path.join(debug_dir, PID_NAME),
        "stdout": os.path.join(debug_dir, STDOUT_NAME),
    }


def _read_int_file(path, default=0):
    """Read a single integer from path (the cursor/pid files). Default if absent
    or unparseable - a missing cursor simply means 'read from the start'."""
    try:
        with open(path, "r", encoding="utf-8") as fh:
            return int(fh.read().strip() or default)
    except (OSError, ValueError):
        return default


def _write_int_file(path, value):
    d = os.path.dirname(path)
    if d:
        os.makedirs(d, exist_ok=True)
    with open(path, "w", encoding="utf-8") as fh:
        fh.write(str(int(value)))


def _write_status(status_path, status):
    """Atomically write the producer status JSON (write temp + replace) so a
    concurrent `status` read never sees a half-written file."""
    d = os.path.dirname(status_path)
    if d:
        os.makedirs(d, exist_ok=True)
    tmp = status_path + ".tmp"
    try:
        with open(tmp, "w", encoding="utf-8") as fh:
            json.dump(status, fh)
        os.replace(tmp, status_path)
    except OSError as e:
        sys.stderr.write(f"[serial_console] could not write status {status_path}: {e}\n")


def _pid_alive(pid):
    """Best-effort liveness check for the producer PID (cross-platform)."""
    if not pid or pid <= 0:
        return False
    if os.name == "nt":
        import subprocess
        try:
            # The PID is coerced to int and the command is a list (no shell),
            # so nothing from the status file can reach a command line as text.
            pid_text = str(int(pid))
            out = subprocess.run(
                ["tasklist", "/FI", "PID eq " + pid_text, "/NH"],
                capture_output=True, text=True, timeout=5).stdout
            return pid_text in out
        except Exception:  # noqa: BLE001 - liveness is best-effort
            return True
    try:
        os.kill(pid, 0)
        return True
    except OSError:
        return False


try:
    import serial
    from serial.tools import list_ports
except ImportError:
    sys.stderr.write("pyserial not installed. Run: pip install pyserial\n")
    sys.exit(2)

# USB descriptor hints for common NXP / SEGGER debug-probe VCOM ports.
PROBE_HINTS = ("jlink", "j-link", "segger", "mcu-link", "lpc-link", "cmsis-dap", "daplink")


def _is_probe(port_info):
    blob = " ".join(str(x) for x in
                    (port_info.description, port_info.manufacturer, port_info.product)).lower()
    return any(h in blob for h in PROBE_HINTS)


def find_probe_ports(all_ports=False):
    """Return a list of candidate VCOM device names.

    By default only debug-probe VCOMs (matched by USB descriptor). With
    all_ports=True, every enumerated serial port. Falls back to all ports if
    no probe VCOM matched but ports exist.
    """
    candidates = list(list_ports.comports())
    if all_ports:
        return [p.device for p in candidates]
    probes = [p.device for p in candidates if _is_probe(p)]
    if probes:
        return probes
    # No descriptor match: fall back to every port so we do not miss the log.
    return [p.device for p in candidates]


def cmd_list(_args):
    ports = list(list_ports.comports())
    if not ports:
        print("No serial ports found.")
        return 0
    for p in ports:
        tag = "  [probe]" if _is_probe(p) else ""
        print(f"{p.device}\t{p.description}\t{p.hwid}{tag}")
    return 0


# ---------------------------------------------------------------------------
# PRODUCER: open the port(s) and continuously APPEND lines to the buffer.
# ---------------------------------------------------------------------------

def _reader_thread(port, baud, combined_fh, per_port_fh, stop_evt,
                   open_status, open_evt):
    """Read one port until stop_evt is set; APPEND port-tagged timestamped lines
    to the shared buffer (never truncated). Signals readiness so the producer
    can report when the port is actually open (the caller must not reset the
    board until then, or the boot banner is lost). Every received chunk bumps
    _last_activity and _counts under _print_lock.
    """
    try:
        ser = serial.Serial(port, baud, timeout=0.5)
    except serial.SerialException as e:
        with _print_lock:
            sys.stderr.write(f"[serial_console] OPEN-FAILED port={port}: {e}\n")
        open_status[port] = False
        open_evt[port].set()
        return
    with _print_lock:
        sys.stderr.write(f"[serial_console] READY port={port} baud={baud}\n")
    open_status[port] = True
    open_evt[port].set()
    with ser:
        buf = b""
        while not stop_evt.is_set():
            try:
                chunk = ser.read(256)
            except serial.SerialException as e:
                with _print_lock:
                    sys.stderr.write(f"[{port}] read error: {e}\n")
                break
            if not chunk:
                continue
            buf += chunk
            while b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
                text = line.decode("utf-8", errors="replace").rstrip("\r")
                stamp = time.strftime("%H:%M:%S")
                rendered = f"[{stamp}] [{port}] {text}"
                # Serialize writes so concurrent threads never interleave a line
                # and so counts/last-activity move together. The buffer is only
                # ever APPENDED to - never seeked or truncated.
                with _print_lock:
                    _last_activity[0] = time.time()
                    _counts["bytes"] += len(chunk)
                    _counts["lines"] += 1
                    if combined_fh:
                        combined_fh.write(rendered + "\n")
                        combined_fh.flush()
                    if per_port_fh:
                        per_port_fh.write(f"[{stamp}] {text}\n")
                        per_port_fh.flush()


def _relaunch_detached(debug_dir, stdout_log):
    """Re-spawn this same script as a FULLY DETACHED grandchild and return its
    PID. The foreground parent calls this, prints the PID, and exits 0 - so the
    launching shell/agent never inherits the producer's never-closing stdout
    pipe (the classic hung-launch cause). Detach is done here, the OS-correct
    way, so the caller need not remember setsid / start / nohup / redirection.

    The child re-runs argv with --background stripped and an internal env flag
    set so it proceeds into the producer path. Its stdout+stderr go to
    stdout_log, stdin to DEVNULL. Returns the child PID.
    """
    import subprocess

    child_argv = [a for a in sys.argv[1:] if a != "--background"]
    cmd = [sys.executable, os.path.abspath(__file__)] + child_argv

    if debug_dir:
        os.makedirs(debug_dir, exist_ok=True)
    log_fh = open(stdout_log, "a", encoding="utf-8", errors="replace")

    child_env = dict(os.environ)
    child_env["_SERIAL_CONSOLE_DETACHED"] = "1"

    popen_kwargs = dict(
        stdin=subprocess.DEVNULL,
        stdout=log_fh,
        stderr=subprocess.STDOUT,
        env=child_env,
        close_fds=True,
    )
    if os.name == "nt":
        detached = getattr(subprocess, "DETACHED_PROCESS", 0x00000008)
        new_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0x00000200)
        popen_kwargs["creationflags"] = detached | new_group
    else:
        popen_kwargs["start_new_session"] = True

    proc = subprocess.Popen(cmd, **popen_kwargs)
    try:
        log_fh.close()
    except OSError:
        pass
    return proc.pid


def cmd_produce(args):
    """PRODUCER entry point. On the first (foreground) call, self-detach and
    return immediately with the child PID. In the detached child, open the
    port(s) and run the append-only capture loop until stopped or bounded out.
    """
    debug_dir = args.dir
    paths = _paths(debug_dir)

    # Foreground parent: detach a child that carries the internal env flag, then
    # return. --background defaults ON for `produce`; --foreground forces the
    # blocking in-process capture (used only by the detached child, or for a
    # deliberately foreground bounded capture).
    detached_child = os.environ.get("_SERIAL_CONSOLE_DETACHED") == "1"
    if not args.foreground and not detached_child:
        os.makedirs(debug_dir, exist_ok=True)
        try:
            pid = _relaunch_detached(debug_dir, paths["stdout"])
        except Exception as e:  # noqa: BLE001 - report any spawn failure cleanly
            sys.stderr.write(f"[serial_console] failed to background: {e}\n")
            return 2
        _write_int_file(paths["pid"], pid)
        sys.stderr.write(
            f"[serial_console] producer detached pid={pid}; buffer "
            f"{paths['buffer']} (pid in {paths['pid']}, own log {paths['stdout']})\n")
        print(pid)
        return 0

    # --- detached child (or --foreground): the actual capture loop ---
    os.makedirs(debug_dir, exist_ok=True)
    # Record our own PID so `stop`/`status` work even in --foreground mode.
    _write_int_file(paths["pid"], os.getpid())

    ports = args.port or find_probe_ports(all_ports=args.all_ports)
    if not ports:
        sys.stderr.write("No serial ports found to monitor. Use the `list` subcommand.\n")
        _write_status(paths["status"], {
            "pid": os.getpid(), "ports": [], "opened": [], "baud": None,
            "running": False, "error": "no-ports"})
        return 1

    # Resolve baud: explicit --baud wins; else auto-detect from --source-dir;
    # else warn and fall back to the default.
    if args.baud is not None:
        baud = args.baud
        sys.stderr.write(f"Using explicit baud {baud}\n")
    else:
        detected = detect_baud(args.source_dir)
        if detected:
            baud = detected
            sys.stderr.write(f"Auto-detected console baud {baud} from {args.source_dir}\n")
        else:
            baud = DEFAULT_BAUD
            sys.stderr.write(
                f"WARNING: no console baud found"
                f"{' in ' + args.source_dir if args.source_dir else ' (no --source-dir given)'}"
                f"; defaulting to {DEFAULT_BAUD}. Pass --baud to override.\n")

    sys.stderr.write(f"Monitoring {len(ports)} port(s) @ {baud} baud: {', '.join(ports)}\n")

    # Open the buffer in APPEND mode - never truncate. Per-port logs likewise.
    combined_fh = open(paths["buffer"], "a", encoding="utf-8", errors="replace")
    per_port_fhs = {}
    if args.per_port_logs:
        for p in ports:
            safe = p.replace("/", "_").replace("\\", "_").replace(":", "")
            per_port_fhs[p] = open(f"{paths['buffer']}.{safe}.log", "a",
                                   encoding="utf-8", errors="replace")

    stop_evt = threading.Event()
    open_status = {}
    open_evt = {p: threading.Event() for p in ports}
    threads = []
    for p in ports:
        t = threading.Thread(target=_reader_thread,
                             args=(p, baud, combined_fh, per_port_fhs.get(p), stop_evt,
                                   open_status, open_evt),
                             daemon=True)
        t.start()
        threads.append(t)

    # Wait until each port has attempted to open (bounded by --open-timeout),
    # then publish an initial status so the caller can confirm readiness before
    # resetting the board.
    open_deadline = time.time() + args.open_timeout if args.open_timeout > 0 else None
    for p in ports:
        remaining = None if open_deadline is None else max(0.0, open_deadline - time.time())
        open_evt[p].wait(timeout=remaining)
    opened = [p for p in ports if open_status.get(p)]
    if opened:
        sys.stderr.write(f"[serial_console] ALL-READY opened={', '.join(opened)}\n")
    else:
        sys.stderr.write("[serial_console] WARNING: no ports opened before timeout\n")

    start = time.time()
    deadline = start + args.seconds if args.seconds > 0 else None
    with _print_lock:
        _last_activity[0] = time.time()

    def publish(running):
        with _print_lock:
            last = _last_activity[0]
            nbytes = _counts["bytes"]
            nlines = _counts["lines"]
        _write_status(paths["status"], {
            "pid": os.getpid(),
            "ports": ports,
            "opened": opened,
            "baud": baud,
            "running": running,
            "bytes": nbytes,
            "lines": nlines,
            "last_activity": last,
            "idle_seconds": round(time.time() - last, 2),
            "started": start,
            "updated": time.time(),
        })

    publish(True)
    try:
        while any(t.is_alive() for t in threads):
            if deadline and time.time() >= deadline:
                sys.stderr.write(
                    f"[serial_console] SECONDS-CAP reached ({args.seconds}s); exiting.\n")
                break
            if args.max_idle > 0:
                with _print_lock:
                    idle = time.time() - _last_activity[0]
                if idle >= args.max_idle:
                    sys.stderr.write(
                        f"[serial_console] MAX-IDLE reached ({args.max_idle}s with no output); "
                        f"exiting.\n")
                    break
            publish(True)
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        stop_evt.set()
        for t in threads:
            t.join(timeout=1.0)
        if combined_fh:
            combined_fh.close()
        for fh in per_port_fhs.values():
            fh.close()
        publish(False)
    return 0


# ---------------------------------------------------------------------------
# CONSUMER: read the buffer FILE from a saved cursor. Never touches the port.
# ---------------------------------------------------------------------------

def _read_from_cursor(buffer_path, cursor_path, advance=True):
    """Return (text, new_offset): everything appended to the buffer since the
    saved cursor byte offset. If advance, persist the new offset so the next
    read continues where this one stopped (idempotent, no re-reads). A cursor
    past the current end (e.g. after the buffer was rotated away) resets to 0."""
    if not os.path.isfile(buffer_path):
        return "", 0
    try:
        size = os.path.getsize(buffer_path)
    except OSError:
        return "", 0
    pos = _read_int_file(cursor_path, 0)
    if pos > size:  # buffer shrank/rotated - start over
        pos = 0
    try:
        with open(buffer_path, "r", encoding="utf-8", errors="replace") as fh:
            fh.seek(pos)
            text = fh.read()
            new_pos = fh.tell()
    except OSError:
        return "", pos
    if advance:
        _write_int_file(cursor_path, new_pos)
    return text, new_pos


def cmd_read(args):
    """Print everything appended to the buffer since the cursor, then advance
    the cursor. Returns immediately - never blocks, never touches the port."""
    paths = _paths(args.dir)
    text, _ = _read_from_cursor(paths["buffer"], paths["cursor"], advance=not args.peek)
    if text:
        sys.stdout.write(text)
        if not text.endswith("\n"):
            sys.stdout.write("\n")
    return 0


def cmd_mark(args):
    """Snap the cursor to the current end of the buffer - a loss-free 'discard
    to now' before a flash/reset, replacing log truncation. The full buffer
    stays on disk; only the consumer's read offset moves."""
    paths = _paths(args.dir)
    size = 0
    if os.path.isfile(paths["buffer"]):
        try:
            size = os.path.getsize(paths["buffer"])
        except OSError:
            size = 0
    _write_int_file(paths["cursor"], size)
    sys.stderr.write(f"[serial_console] MARK cursor={size} ({paths['buffer']})\n")
    return 0


def cmd_wait(args):
    """Block until NEW output appears past the cursor (optionally matching a
    regex), then print the new text, advance the cursor, and exit 0. Exit 1 on
    timeout. Bounded by --timeout; only touches the buffer FILE, never the port.
    """
    paths = _paths(args.dir)
    rx = re.compile(args.pattern) if args.pattern else None
    deadline = time.time() + args.timeout if args.timeout > 0 else None
    while True:
        text, _ = _read_from_cursor(paths["buffer"], paths["cursor"], advance=True)
        if text:
            matched = None
            if rx is None:
                for line in text.splitlines():
                    if line.strip():
                        matched = line
                        break
            else:
                for line in text.splitlines():
                    if rx.search(line):
                        matched = line
                        break
            # Always surface the new text we consumed so nothing is lost even
            # when we are waiting for a specific later line.
            sys.stdout.write(text)
            if not text.endswith("\n"):
                sys.stdout.write("\n")
            if matched is not None:
                sys.stderr.write(f"[serial_console] WAIT-MATCH: {matched}\n")
                return 0
            # New text but no match yet: keep waiting (cursor already advanced).
        if deadline and time.time() >= deadline:
            what = "pattern " + repr(args.pattern) if args.pattern else "any output"
            sys.stderr.write(
                f"[serial_console] WAIT-TIMEOUT after {args.timeout}s waiting for "
                f"{what} in {paths['buffer']}\n")
            return 1
        time.sleep(0.25)


def cmd_status(args):
    """Print the producer status JSON (ports, baud, counts, idle, pid) and note
    whether the producer PID is still alive. Lets the agent tell 'board silent'
    from 'producer died'. Never blocks."""
    paths = _paths(args.dir)
    status = {}
    if os.path.isfile(paths["status"]):
        try:
            with open(paths["status"], "r", encoding="utf-8") as fh:
                status = json.load(fh)
        except (OSError, ValueError):
            status = {}
    pid = status.get("pid") or _read_int_file(paths["pid"], 0)
    status["pid_alive"] = _pid_alive(pid)
    status["cursor"] = _read_int_file(paths["cursor"], 0)
    if os.path.isfile(paths["buffer"]):
        try:
            status["buffer_size"] = os.path.getsize(paths["buffer"])
        except OSError:
            status["buffer_size"] = None
    print(json.dumps(status, indent=2))
    return 0


def cmd_stop(args):
    """Terminate the producer (from its pid file) so the COM port(s) are freed.
    Idempotent: a missing/dead PID is reported, not an error."""
    paths = _paths(args.dir)
    pid = _read_int_file(paths["pid"], 0)
    if not pid:
        sys.stderr.write(f"[serial_console] no pid file at {paths['pid']}; nothing to stop.\n")
        return 0
    if not _pid_alive(pid):
        sys.stderr.write(f"[serial_console] producer pid={pid} not running (already stopped).\n")
        return 0
    if os.name == "nt":
        import subprocess
        try:
            subprocess.run(["taskkill", "/PID", str(pid), "/F"],
                           capture_output=True, text=True, timeout=10)
        except Exception as e:  # noqa: BLE001
            sys.stderr.write(f"[serial_console] taskkill pid={pid} failed: {e}\n")
            return 1
    else:
        import signal
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError as e:
            sys.stderr.write(f"[serial_console] kill pid={pid} failed: {e}\n")
            return 1
    sys.stderr.write(f"[serial_console] stopped producer pid={pid}; COM port(s) released.\n")
    return 0


# ---------------------------------------------------------------------------
# CLI: subcommands make the producer and consumer roles impossible to confuse.
# ---------------------------------------------------------------------------

def _add_dir(sp):
    sp.add_argument("--dir", required=True,
                    help="shared debug directory holding the buffer + sidecar files "
                         "(e.g. ./output/<demo>/debug)")


def main(argv=None):
    ap = argparse.ArgumentParser(
        description="Serial (VCOM) debug-console producer/consumer for fpoc-runtime-debug.")
    sub = ap.add_subparsers(dest="command", required=True)

    # list
    sp_list = sub.add_parser("list", help="list serial ports (tags probe VCOMs) and exit")
    sp_list.set_defaults(func=cmd_list)

    # produce
    sp_prod = sub.add_parser("produce",
                             help="PRODUCER: self-detach and continuously append serial output to the buffer")
    _add_dir(sp_prod)
    sp_prod.add_argument("--port", action="append", default=[],
                         help="serial port to monitor (repeatable); auto-detect all probe VCOMs if omitted")
    sp_prod.add_argument("--all-ports", action="store_true",
                         help="monitor every enumerated port, not just debug-probe VCOMs")
    sp_prod.add_argument("--baud", type=int, default=None,
                         help="baud rate; if omitted, auto-detect from --source-dir then default 115200")
    sp_prod.add_argument("--source-dir",
                         help="firmware source/build dir to grep for the console baud when --baud is omitted")
    sp_prod.add_argument("--per-port-logs", action="store_true",
                         help="also write a per-port buffer next to the combined one (<buffer>.<PORT>.log)")
    sp_prod.add_argument("--open-timeout", type=float, default=DEFAULT_OPEN_TIMEOUT,
                         help=f"max seconds to wait for each port to open before reporting ready "
                              f"(default {DEFAULT_OPEN_TIMEOUT}; 0 = wait forever)")
    sp_prod.add_argument("--seconds", type=float, default=0.0,
                         help="hard wall-clock cap: capture for N seconds then exit; 0 = until stopped. "
                              "Set a bit above the debug budget as a fail-safe so the reader (and the "
                              "held COM port) cannot linger forever if teardown is skipped")
    sp_prod.add_argument("--max-idle", type=float, default=0.0,
                         help="exit if no bytes arrive on any port for N seconds (0 = disabled). A "
                              "backstop against a runaway reader; leave off for legitimately silent apps")
    sp_prod.add_argument("--foreground", action="store_true",
                         help="do NOT self-detach; run the capture loop in THIS process (blocks). "
                              "Normally the producer backgrounds itself; use this only for a "
                              "deliberately foreground bounded capture")
    sp_prod.set_defaults(func=cmd_produce)

    # read
    sp_read = sub.add_parser("read",
                             help="CONSUMER: print buffer output since the cursor and advance it (immediate)")
    _add_dir(sp_read)
    sp_read.add_argument("--peek", action="store_true",
                         help="do not advance the cursor (re-readable); default advances it")
    sp_read.set_defaults(func=cmd_read)

    # wait
    sp_wait = sub.add_parser("wait",
                             help="CONSUMER: block until new/matching output past the cursor, then return")
    _add_dir(sp_wait)
    sp_wait.add_argument("--pattern", default=None,
                         help="regex to wait for; omit to wait for the first new non-empty line")
    sp_wait.add_argument("--timeout", type=float, default=DEFAULT_WAIT_TIMEOUT,
                         help=f"max seconds to wait (default {DEFAULT_WAIT_TIMEOUT}; 0 = wait forever)")
    sp_wait.set_defaults(func=cmd_wait)

    # mark
    sp_mark = sub.add_parser("mark",
                             help="snap the cursor to the current end of the buffer (loss-free 'clear')")
    _add_dir(sp_mark)
    sp_mark.set_defaults(func=cmd_mark)

    # status
    sp_stat = sub.add_parser("status",
                             help="print producer status JSON (ports/baud/counts/idle/pid + liveness)")
    _add_dir(sp_stat)
    sp_stat.set_defaults(func=cmd_status)

    # stop
    sp_stop = sub.add_parser("stop",
                             help="teardown: stop the producer (from its pid file) and free the port(s)")
    _add_dir(sp_stop)
    sp_stop.set_defaults(func=cmd_stop)

    args = ap.parse_args(argv)
    return args.func(args)



if __name__ == "__main__":
    sys.exit(main())
