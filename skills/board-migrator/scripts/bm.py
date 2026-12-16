#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""bm.py - the one cross-platform entry point of the board-migrator skill.

The same command works on Windows, Linux and macOS, so the phase text does not
need a bash version and a cmd version of every step.

Commands
  env [--config FILE] [--quiet]
      The Phase 0 preflight: Python 3.8+, ARM GCC, CMake, Ninja or Make, and the
      jsonschema package (a warning only). With --config the tools.* paths of the
      migration config go to PATH and its env.* values are applied when unset.
      Prints SKILL_DIR=, JSONSCHEMA=ok|missing, ENV_CHECK_RESULT=ok|fail.
      Exit 0 ok, 30 an essential tool is missing.
  probe
      The Phase 0 install probe (Step A0): what a script can see is missing, with no
      changes: the Python packages, the VS Code extensions of MCUXpresso and the jlink
      server, Node.js, and on Windows SEGGER J-Link (installed, and the VS Code setting
      jlinkMcp.jlink.installDir names its folder), the NXP Config Tools, the MCUXpresso
      Installer and winget. Prints PLATFORM=, MISSING|item|why|installer guide section,
      AGENT_CHECK|tool|how (tools only the agent can test) and PROBE_RESULT=ok|missing.
      Exit 0 ok, 31 something is missing. Installs nothing: the board-migrator-installer
      skill (/board-migrator-installer) installs what is missing, after the user's yes.
  build [PROJECT] [CONFIG] [--migration-config FILE]
      The Phase 7 build: cmake preset, then build, from inside the project,
      output teed to <project>/<config>/build.log, then a check that an .elf or
      .bin exists. Prints BUILD_LOG=, BUILD_DIR=, BUILD_COMPILE_COMMANDS= (when
      the build wrote it), BUILD_ARTIFACT= (on pass), BUILD_RESULT=pass|fail.
      Exit 0 pass, 1 fail, 2 usage or setup problem.
  config find|draft|write|sdk-check [ARGS...]
      The Phase 0 migration config helper (scripts/init_config.py): find the
      config, draft one from the workspace root, write it after the user
      confirmed it, and compare the EVK SDK with the SDKs registered with the
      MCUXpresso extension. Arguments go to init_config.py unchanged.
  inputs {build|status|search|page|outline|cite|check-citations} [options]
      The Phase 1 page index of the user's documents (scripts/inputs_index.py): build it once,
      then search it and read one page at a time, so every fact can cite a document and a
      page. Arguments go to inputs_index.py unchanged; --out DIR may be given anywhere.
  inputs tables {build|status|net|pin|part|search} [options]
  inputs unverified [--check]
      BOM and netlist files (KiCad, CSV, Telesis or Protel text, IPC-D-356; BOM as CSV or
      XLSX) and schematic PDFs (leads only, marked unreliable): scripts/inputs_tables.py.
      'unverified' writes the list of facts that rest only on a PDF or an unindexed document,
      for the user to confirm at the plan gate.
  inputs sdk {build|status|board|device|driver|example|search} [options]
      The structure index of the EVK SDK (scripts/inputs_sdk.py): boards, devices with
      their linker and startup files, drivers and examples, found without listing the
      tree each time. Structure only: no SDK file text is stored.
  run [--config FILE] SKILL SCRIPT [ARGS...]
      Run scripts/SCRIPT.py of a skill (a folder next to this skill's folder) with this
      Python. With --config the
      migration config is applied to this one call, so nothing has to be
      reloaded by hand (environment variables do not survive between agent
      calls). Everything after SCRIPT goes to the script unchanged and its exit
      code is returned. Exit 2 when the skill or script is not found.

Environment
  BOARDMIG_PYTHON       interpreter used by the .sh / .bat wrappers
  BOARDMIG_NXP_ROOT     folder that holds the MCUX_CFG_* Config Tools (probe; default: the NXP
                        folder on drive C)

Standard library only. The syntax is kept simple so that an old Python can still
start this file and report that it is too old.
"""
import argparse
import glob
import importlib.util
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
if HERE not in sys.path:
    sys.path.insert(0, HERE)

import build_env_from_mcux  # noqa: E402

# The skills sit side by side in one skills folder, so another skill is
# the folder next to this one.
OWN_DIR = os.path.dirname(HERE)          # .../board-migrator
SKILLS_ROOT = os.path.dirname(OWN_DIR)   # the folder that holds all the skills
MIN_PYTHON = (3, 8)
EXIT_ENV_FAIL = 30
VERSION_TIMEOUT = 20
CONFIG_TIMEOUT = 60
ARTIFACT_MAX_DIR_DEPTH = 2     # same reach as `find -maxdepth 3` from the build folder
ARTIFACT_SKIP_DIRS = ("CMakeFiles",)
TOOL_PATH_KEYS = ("TOOL_ARM_GCC_BIN", "TOOL_CMAKE", "TOOL_NINJA", "TOOL_MAKE",
                  "TOOL_PYTHON", "TOOL_JLINK")
APT_PACKAGES = {"python3": "python3", "arm-none-eabi-gcc": "gcc-arm-none-eabi",
                "cmake": "cmake", "ninja": "ninja-build"}


# --------------------------------------------------------------------------
# Output helpers
# --------------------------------------------------------------------------
def _write(stream, text):
    try:
        stream.write(text)
    except UnicodeEncodeError:
        enc = getattr(stream, "encoding", None) or "ascii"
        stream.write(text.encode(enc, "replace").decode(enc, "replace"))
    stream.flush()


def say(text="", err=False):
    _write(sys.stderr if err else sys.stdout, text + "\n")


def raw_out(data):
    """Write bytes to stdout (build output is passed through unchanged)."""
    try:
        sys.stdout.flush()
        sys.stdout.buffer.write(data)
        sys.stdout.buffer.flush()
    except (AttributeError, ValueError):
        _write(sys.stdout, data.decode("utf-8", "replace"))


# --------------------------------------------------------------------------
# Migration config (tools.* and env.*), applied to this process only
# --------------------------------------------------------------------------
_KEY_RE = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


def parse_kv_lines(text):
    """Parse the shell-quoted KEY='value' lines of load_config.py --quiet."""
    pairs = []
    for line in text.splitlines():
        if "=" not in line:
            continue
        key, _, raw = line.partition("=")
        key = key.strip()
        if not _KEY_RE.match(key):
            continue
        try:
            parts = shlex.split(raw)
            val = parts[0] if parts else ""
        except ValueError:
            val = raw.strip().strip("'")
        pairs.append((key, val))
    return pairs


def load_config_pairs(cfg_path):
    """Run load_config.py and return its KEY=VALUE pairs, or None when it failed."""
    script = os.path.join(HERE, "load_config.py")
    try:
        proc = subprocess.run([sys.executable, script, "--config", cfg_path, "--quiet"],
                              stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=CONFIG_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return None
    pairs = parse_kv_lines(proc.stdout.decode("utf-8", "replace"))
    if dict(pairs).get("CONFIG_LOADED") != "1":
        return None
    return pairs


def prepend_tool_path(path):
    """Put a directory (or the directory of an executable) first on PATH."""
    if not path:
        return False
    if os.path.isdir(path):
        folder = path
    elif os.path.isfile(path):
        folder = os.path.dirname(path)
    else:
        return False
    os.environ["PATH"] = folder + os.pathsep + os.environ.get("PATH", "")
    return True


def apply_config_pairs(pairs):
    """Apply tools.* to PATH and env.* when unset. Returns the messages to show."""
    messages = []
    values = dict(pairs)
    for key in TOOL_PATH_KEYS:
        prepend_tool_path(values.get(key, ""))
    for key, val in pairs:
        if key.startswith("ENV_APPLY_"):
            name = key[len("ENV_APPLY_"):]
            if name and not os.environ.get(name):
                os.environ[name] = val
                messages.append("Applied env %s from config" % name)
    tools_path = values.get("TOOL_CONFIG_TOOLS_PATH", "")
    if tools_path and not os.environ.get("MCUX_CONFIG_TOOLS_PATH"):
        os.environ["MCUX_CONFIG_TOOLS_PATH"] = tools_path
        messages.append("Applied MCUX_CONFIG_TOOLS_PATH from config")
    return messages


def apply_config_strict(cfg_path):
    """For run/build: a config that cannot be loaded is an error. None on success."""
    if not os.path.isfile(cfg_path):
        return "migration config not found: %s" % cfg_path
    pairs = load_config_pairs(cfg_path)
    if pairs is None:
        return "migration config could not be loaded: %s (run load_config.py on it)" % cfg_path
    apply_config_pairs(pairs)
    return None


# --------------------------------------------------------------------------
# env (Phase 0 preflight)
# --------------------------------------------------------------------------
def python_ok(version_info):
    return tuple(version_info[:2]) >= MIN_PYTHON


def jsonschema_state():
    try:
        return "ok" if importlib.util.find_spec("jsonschema") is not None else "missing"
    except (ImportError, ValueError):
        return "missing"


def tool_version(path):
    """First output line of `<tool> --version`, or "" (never fails the check)."""
    try:
        proc = subprocess.run([path, "--version"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              timeout=VERSION_TIMEOUT)
    except (OSError, subprocess.SubprocessError):
        return ""
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        if line.strip():
            return line.strip()
    return ""


def cmd_env(argv):
    ap = argparse.ArgumentParser(prog="bm.py env")
    ap.add_argument("--config", "--migration-config", dest="config", default=None)
    ap.add_argument("--quiet", action="store_true")
    args = ap.parse_args(argv)
    quiet = args.quiet

    def log(msg):
        say(msg, err=quiet)

    def ok(msg):
        log("[OK]    " + msg)

    def warn(msg):
        log("[WARN]  " + msg)

    def fail(msg):
        log("[FAIL]  " + msg)

    def info(msg):
        log("[INFO]  " + msg)

    log("=" * 40)
    log(" Board Migrator - Phase 0 Preflight")
    log("=" * 40)

    skill_dir = OWN_DIR
    ok("SKILL_DIR=%s" % skill_dir)

    # Optional migration config: tools.* first on PATH, env.* only when unset.
    if args.config:
        if not os.path.isfile(args.config):
            warn("Config path not found: %s (continuing with PATH discovery)" % args.config)
        else:
            pairs = load_config_pairs(args.config)
            if pairs is None:
                warn("Config given but produced no values: %s" % args.config)
            else:
                ok("Loaded migration config: %s" % args.config)
                for message in apply_config_pairs(pairs):
                    ok(message)

    essential_fail = False
    missing = []

    version = "%d.%d.%d" % tuple(sys.version_info[:3])
    if python_ok(sys.version_info):
        ok("Python: %s (%s)" % (version, sys.executable))
    else:
        fail("Python %s is too old: %d.%d or newer is required (%s)"
             % (version, MIN_PYTHON[0], MIN_PYTHON[1], sys.executable))
        missing.append("python3")
        essential_fail = True

    schema = jsonschema_state()
    if schema == "ok":
        ok("jsonschema package present")
    else:
        warn("jsonschema package not installed (needed by validate_artifact.py): "
             "pip install jsonschema")

    def check_tool(command, label):
        path = shutil.which(command)
        if path:
            ver = tool_version(path)
            ok("%s: %s" % (label, ver or path))
            return True
        fail("%s not found (command: %s)" % (label, command))
        missing.append(command)
        return False

    if not check_tool("arm-none-eabi-gcc", "ARM GCC toolchain"):
        essential_fail = True
    if not check_tool("cmake", "CMake"):
        essential_fail = True

    ninja = shutil.which("ninja")
    make = shutil.which("make")
    if ninja:
        ok("Ninja: %s" % (tool_version(ninja) or ninja))
    elif make:
        ok("Make: %s" % (tool_version(make) or make))
    else:
        fail("Neither ninja nor make found")
        missing.append("ninja")
        essential_fail = True

    log("")
    log("=" * 40)
    log(" Summary")
    log("=" * 40)
    if essential_fail:
        fail("Essential tools missing: %s" % " ".join(missing))
        log("")
        if os.name == "nt":
            log("On Windows, install the MCUXpresso VSCode extension toolchain, ARM GCC,")
            log("CMake, and Ninja, then re-run this check.")
        else:
            packages = " ".join(APT_PACKAGES.get(m, m) for m in missing)
            log("Install with your package manager (apt package names on Debian/Ubuntu):")
            log("  %s" % packages)
            log("On macOS use brew; on Windows the MCUXpresso VSCode extension toolchain.")
        result = "fail"
        code = EXIT_ENV_FAIL
    else:
        ok("All checks passed. Ready for Phase 1.")
        info("Confirm the REQUIRED inputs exist: SOURCE_PROJECT and EVK_SDK.")
        info("OPTIONAL inputs (use whichever the project has): SOURCE_CONFIG,")
        info("TARGET_BOARD_CONFIG, SOURCE_DOCS, TARGET_DOCS, EVK_DESIGN.")
        result = "ok"
        code = 0

    say("SKILL_DIR=%s" % skill_dir)
    say("JSONSCHEMA=%s" % schema)
    say("ENV_CHECK_RESULT=%s" % result)
    return code


# --------------------------------------------------------------------------
# build (Phase 7)
# --------------------------------------------------------------------------
def candidate_projects(cwd):
    """Projects under ./output (a folder with mcux_include.json or CMakePresets.json)."""
    out = os.path.join(cwd, "output")
    found = []
    if os.path.isdir(out):
        for name in sorted(os.listdir(out)):
            d = os.path.join(out, name)
            if os.path.isdir(d) and (os.path.isfile(os.path.join(d, "mcux_include.json"))
                                     or os.path.isfile(os.path.join(d, "CMakePresets.json"))):
                found.append(d)
    return found


def find_artifact(build_dir):
    """The .elf (preferred) or .bin to report. Same rule on every OS.

    Searches the build folder and up to two folder levels below it, skips
    CMakeFiles, and picks the first by (.elf before .bin, then path order).
    """
    best = None
    for root, dirs, files in os.walk(build_dir):
        rel = os.path.relpath(root, build_dir)
        depth = 0 if rel == "." else rel.count(os.sep) + 1
        dirs[:] = sorted(d for d in dirs if d not in ARTIFACT_SKIP_DIRS)
        if depth >= ARTIFACT_MAX_DIR_DEPTH:
            dirs[:] = []
        for name in files:
            low = name.lower()
            if low.endswith(".elf"):
                rank = 0
            elif low.endswith(".bin"):
                rank = 1
            else:
                continue
            path = os.path.join(root, name)
            key = (rank, path.lower())
            if best is None or key < best[0]:
                best = (key, path)
    return best[1] if best else ""


def run_logged(cmd, cwd, log_fh, label):
    """Run cmd, copy its output to stdout and to the log. Returns the exit code."""
    header = ("=== %s ===\n" % label).encode("ascii", "replace")
    raw_out(header)
    log_fh.write(header)
    try:
        proc = subprocess.Popen(cmd, cwd=cwd, stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    except OSError as exc:
        line = ("bm.py: could not start %s: %s\n" % (cmd[0], exc)).encode("utf-8", "replace")
        raw_out(line)
        log_fh.write(line)
        return 127
    for line in iter(proc.stdout.readline, b""):
        raw_out(line)
        log_fh.write(line)
    proc.stdout.close()
    return proc.wait()


def journal_build(out_dir, project, config, result, rc, artifact, log_path):
    """Best effort: record the build in the journal when one exists. Never fails the build."""
    if not os.path.isfile(os.path.join(out_dir, ".boardmig", "journal.jsonl")):
        return
    cmd = [sys.executable, os.path.join(HERE, "journal.py"), "--out", out_dir, "build-result",
           "--project", project, "--config", config, "--result", result,
           "--rc", str(rc), "--artifact", artifact, "--log", log_path]
    try:
        subprocess.run(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                       stderr=subprocess.DEVNULL, timeout=120)
    except (OSError, subprocess.SubprocessError):
        pass


def cmd_build(argv):
    ap = argparse.ArgumentParser(prog="bm.py build")
    ap.add_argument("project", nargs="?", default="")
    ap.add_argument("config", nargs="?", default="debug")
    ap.add_argument("--migration-config", dest="migration_config", default=None)
    args = ap.parse_args(argv)
    config = args.config or "debug"

    if args.migration_config:
        problem = apply_config_strict(args.migration_config)
        if problem:
            say("ERROR: %s" % problem, err=True)
            say("BUILD_RESULT=fail")
            return 2

    project = args.project
    if not project:
        found = candidate_projects(os.getcwd())
        if len(found) != 1:
            say("ERROR: could not auto-select a project under ./output (found %d)." % len(found),
                err=True)
            say("Pass the project directory explicitly: bm.py build <project-dir> [config]",
                err=True)
            say("BUILD_RESULT=fail")
            return 2
        project = found[0]

    if not os.path.isdir(project):
        say("ERROR: project directory not found: '%s'" % project, err=True)
        say("BUILD_RESULT=fail")
        return 2

    project = os.path.abspath(project)
    build_dir = os.path.join(project, config)
    log_path = os.path.join(build_dir, "build.log")
    say("[build_project] project : %s" % project)
    say("[build_project] config  : %s" % config)
    say("[build_project] logdir  : %s" % build_dir)

    # Build environment from mcux_include.json (best effort).
    mcux = os.path.join(project, "mcux_include.json")
    if os.path.isfile(mcux):
        env = build_env_from_mcux.read_env(mcux, config)
        for key in build_env_from_mcux.KEYS:
            val = env.get(key)
            if not val:
                continue
            if key == "MCUX_VENV_PATH":
                os.environ["PATH"] = val + os.pathsep + os.environ.get("PATH", "")
                say("[build_project] PATH+=%s" % val)
            else:
                os.environ[key] = val
                say("[build_project] %s=%s" % (key, val))
    else:
        say("[build_project] NOTE: no mcux_include.json at %s - relying on the ambient "
            "environment." % mcux, err=True)

    try:
        os.makedirs(build_dir, exist_ok=True)
        log_fh = open(log_path, "wb")
    except OSError as exc:
        say("ERROR: cannot write the build log %s: %s" % (log_path, exc), err=True)
        say("BUILD_RESULT=fail")
        return 2

    cmake = shutil.which("cmake") or "cmake"
    with log_fh:
        rc1 = run_logged([cmake, "--preset", config], project, log_fh,
                         "cmake --preset %s" % config)
        if rc1 == 0:
            rc2 = run_logged([cmake, "--build", "--preset", config], project, log_fh,
                             "cmake --build --preset %s" % config)
        else:
            rc2 = 0
            note = ("=== cmake --build --preset %s skipped: the configure step failed ===\n"
                    % config).encode("ascii", "replace")
            raw_out(note)
            log_fh.write(note)
    build_rc = rc1 if rc1 != 0 else rc2

    artifact = find_artifact(build_dir) if os.path.isdir(build_dir) else ""
    passed = build_rc == 0 and bool(artifact)
    journal_build(os.path.dirname(project), project, config, "pass" if passed else "fail",
                  build_rc, artifact, log_path)

    say("BUILD_LOG=%s" % log_path)
    say("BUILD_DIR=%s" % build_dir)
    compile_commands = os.path.join(build_dir, "compile_commands.json")
    if os.path.isfile(compile_commands):
        say("BUILD_COMPILE_COMMANDS=%s" % compile_commands)
    if passed:
        say("BUILD_ARTIFACT=%s" % artifact)
        say("BUILD_RESULT=pass")
        return 0
    if build_rc != 0:
        say("[build_project] cmake exited %d. See %s." % (build_rc, log_path), err=True)
    else:
        say("[build_project] build reported success but no .elf/.bin found under %s."
            % build_dir, err=True)
    say("BUILD_RESULT=fail")
    return 1


# --------------------------------------------------------------------------
# run
# --------------------------------------------------------------------------
RUN_USAGE = "usage: bm.py run [--config FILE] SKILL SCRIPT [ARGS...]"


def cmd_run(argv):
    config = None
    i = 0
    while i < len(argv) and argv[i].startswith("-"):
        opt = argv[i]
        if opt in ("-h", "--help"):
            say(RUN_USAGE)
            return 0
        if opt in ("--config", "--migration-config") and i + 1 < len(argv):
            config = argv[i + 1]
            i += 2
        elif opt.startswith("--config="):
            config = opt.split("=", 1)[1]
            i += 1
        else:
            say("bm.py run: unknown or incomplete option %s" % opt, err=True)
            say(RUN_USAGE, err=True)
            return 2
    rest = argv[i:]
    if len(rest) < 2:
        say(RUN_USAGE, err=True)
        return 2
    skill, script, script_args = rest[0], rest[1], rest[2:]

    name = script if script.lower().endswith(".py") else script + ".py"
    if os.path.basename(name) != name:
        say("bm.py run: give the script name only (no folder): %s" % script, err=True)
        return 2

    folder = os.path.join(SKILLS_ROOT, skill)
    if os.path.basename(skill) != skill or not os.path.isfile(os.path.join(folder, "SKILL.md")):
        say("bm.py run: skill '%s' not found next to this skill (%s)" % (skill, SKILLS_ROOT), err=True)
        return 2
    path = os.path.join(folder, "scripts", name)
    if not os.path.isfile(path):
        scripts_dir = os.path.join(folder, "scripts")
        available = []
        if os.path.isdir(scripts_dir):
            available = sorted(f[:-3] for f in os.listdir(scripts_dir) if f.endswith(".py"))
        say("bm.py run: no script '%s' in %s" % (name, scripts_dir), err=True)
        say("available: %s" % ", ".join(available), err=True)
        return 2

    if config:
        problem = apply_config_strict(config)
        if problem:
            say("bm.py run: %s" % problem, err=True)
            return 2

    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.call([sys.executable, path] + script_args)


# --------------------------------------------------------------------------
# config (Phase 0 migration config helper)
# --------------------------------------------------------------------------
CONFIG_SUBCOMMANDS = ("find", "draft", "write", "sdk-check")
CONFIG_USAGE = "usage: bm.py config {find|draft|write|sdk-check} [options]"


def cmd_config(argv):
    if not argv or argv[0] in ("-h", "--help"):
        say(CONFIG_USAGE, err=not argv)
        return 0 if argv else 2
    if argv[0] not in CONFIG_SUBCOMMANDS:
        say("bm.py config: unknown subcommand '%s'" % argv[0], err=True)
        say(CONFIG_USAGE, err=True)
        return 2
    script = os.path.join(HERE, "init_config.py")
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.call([sys.executable, script] + argv)


# --------------------------------------------------------------------------
# inputs (Phase 1 page index of the user's documents)
# --------------------------------------------------------------------------
INPUTS_SUBCOMMANDS = ("build", "status", "search", "page", "outline", "cite", "check-citations")
INPUTS_USAGE = ("usage: bm.py inputs {build|status|search|page|outline|cite|check-citations} "
                "[options]\n       bm.py inputs tables {build|status|net|pin|part|search} "
                "[options]\n       bm.py inputs unverified [--check]"
                "\n       bm.py inputs sdk {build|status|board|device|driver|example|search} "
                "[options]")
TABLES_SUBCOMMANDS = ("build", "status", "net", "pin", "part", "search")
SDK_SUBCOMMANDS = ("build", "status", "board", "device", "driver", "example", "search")


def cmd_inputs(argv):
    if not argv or argv[0] in ("-h", "--help"):
        say(INPUTS_USAGE, err=not argv)
        return 0 if argv else 2
    script = os.path.join(HERE, "inputs_index.py")
    head = argv[:1]
    rest_in = argv[1:]
    if argv[0] == "tables":
        if len(argv) < 2 or argv[1] not in TABLES_SUBCOMMANDS:
            say("bm.py inputs tables: needs one of %s" % ", ".join(TABLES_SUBCOMMANDS), err=True)
            say(INPUTS_USAGE, err=True)
            return 2
        script = os.path.join(HERE, "inputs_tables.py")
        head, rest_in = argv[1:2], argv[2:]
    elif argv[0] == "sdk":
        if len(argv) < 2 or argv[1] not in SDK_SUBCOMMANDS:
            say("bm.py inputs sdk: needs one of %s" % ", ".join(SDK_SUBCOMMANDS), err=True)
            say(INPUTS_USAGE, err=True)
            return 2
        script = os.path.join(HERE, "inputs_sdk.py")
        head, rest_in = argv[1:2], argv[2:]
    elif argv[0] == "unverified":
        script = os.path.join(HERE, "inputs_tables.py")
    elif argv[0] not in INPUTS_SUBCOMMANDS:
        say("bm.py inputs: unknown subcommand '%s'" % argv[0], err=True)
        say(INPUTS_USAGE, err=True)
        return 2
    # --out goes before the subcommand for the script; accept it anywhere here
    argv = head + rest_in
    rest, out = [], None
    i = 1
    while i < len(argv):
        if argv[i] == "--out" and i + 1 < len(argv):
            out = argv[i + 1]
            i += 2
            continue
        rest.append(argv[i])
        i += 1
    cmd = [sys.executable, script]
    if out:
        cmd += ["--out", out]
    sys.stdout.flush()
    sys.stderr.flush()
    return subprocess.call(cmd + [argv[0]] + rest)


# --------------------------------------------------------------------------
# probe (Phase 0, Step A0: what is missing, with no changes)
# --------------------------------------------------------------------------
EXIT_PROBE_MISSING = 31
EXT_MCUXPRESSO = "nxpsemiconductors.mcuxpresso"
EXT_JLINK = "klievan.jlink-mcp"
PY_PACKAGES = (("jsonschema", "jsonschema"), ("pypdf", "pypdf"), ("openpyxl", "openpyxl"),
               ("serial", "pyserial"))
PROBE_NXP_ROOT = r"C:\NXP"
# The only environment variables the probe reads (it never copies the whole environment).
PROBE_ENV_KEYS = ("LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)",
                  "MCUX_CONFIG_TOOLS_PATH", "BOARDMIG_NXP_ROOT")


def module_present(name):
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


def code_extensions():
    """(code path or "", set of lower-case extension ids). Never raises."""
    code = shutil.which("code")
    if not code:
        return "", set()
    try:
        proc = subprocess.run([code, "--list-extensions"], stdin=subprocess.DEVNULL,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                              timeout=VERSION_TIMEOUT * 3)
    except (OSError, subprocess.SubprocessError):
        return code, set()
    found = set()
    for line in proc.stdout.decode("utf-8", "replace").splitlines():
        if line.strip():
            found.add(line.strip().lower())
    return code, found


JLINK_SETTING = "jlinkMcp.jlink.installDir"


def jlink_version_key(folder):
    """Sort key of a JLink_V<digits> folder name (V980 is 9.80, V952 is 9.52)."""
    m = re.search(r"JLink_V(\d+)", os.path.basename(folder), re.I)
    return int(m.group(1)) if m else -1


def jlink_folders(env):
    """The J-Link folders under Program Files\\SEGGER that hold JLink.exe, oldest first."""
    found = []
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = env.get(key, "")
        if base:
            found += glob.glob(os.path.join(base, "SEGGER", "JLink*"))
    return sorted((f for f in found if os.path.isfile(os.path.join(f, "JLink.exe"))),
                  key=jlink_version_key)


def jlink_install_folder(env):
    """The newest J-Link folder, else the folder of a JLink found on PATH, else ''. The folder
    is the check, not PATH: what PATH finds depends on the shell and on when VS Code started."""
    folders = jlink_folders(env)
    if folders:
        return folders[-1]
    on_path = shutil.which("JLink") or shutil.which("JLinkExe")
    return os.path.dirname(on_path) if on_path else ""


def segger_state(env):
    """'ok' (a J-Link folder was found) or 'missing'."""
    return "ok" if jlink_install_folder(env) else "missing"


def vscode_settings_path(env):
    """The VS Code user settings file (Windows), or '' when APPDATA is unknown."""
    appdata = env.get("APPDATA", "")
    return os.path.join(appdata, "Code", "User", "settings.json") if appdata else ""


def read_vscode_settings(path):
    """(parse, data): parse is 'ok' (plain JSON object), 'missing' (no file) or 'not_json'
    (for example comments in it, which VS Code allows but the agent will not edit)."""
    if not path or not os.path.isfile(path):
        return "missing", {}
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return "not_json", {}
    if not isinstance(data, dict):
        return "not_json", {}
    return "ok", data


def jlink_setting_state(env):
    """(state, value) of jlinkMcp.jlink.installDir in the VS Code user settings: 'ok' (it names
    a folder that holds JLink.exe), 'unset', 'wrong' (it names a folder without JLink.exe) or
    'unreadable' (the settings file is not plain JSON). The jlink MCP server only finds an
    unversioned SEGGER\\JLink folder by itself; a JLink_V<version> folder needs this setting."""
    parse, data = read_vscode_settings(vscode_settings_path(env))
    if parse == "not_json":
        return "unreadable", ""
    value = data.get(JLINK_SETTING, "")
    if not isinstance(value, str) or not value.strip():
        return "unset", ""
    if os.path.isfile(os.path.join(value, "JLink.exe")):
        return "ok", value
    return "wrong", value


def jlink_setting_why(state, folder):
    if state == "unreadable":
        return ("the VS Code user settings are not plain JSON, so show the user the line to add: "
                "%s = %s" % (JLINK_SETTING, folder))
    if state == "wrong":
        return ("%s names a folder without JLink.exe (set it to %s)" % (JLINK_SETTING, folder))
    return ("%s is not set, and the jlink MCP server does not find a J-Link folder with a "
            "version in its name by itself (set it to %s)" % (JLINK_SETTING, folder))


def node_present(env):
    """Node.js is installed: node is on PATH, or Program Files\\nodejs holds node.exe. The
    folder counts because a PATH that was set after VS Code started is not seen yet."""
    if shutil.which("node"):
        return True
    for key in ("ProgramFiles", "ProgramFiles(x86)"):
        base = env.get(key, "")
        if base and os.path.isfile(os.path.join(base, "nodejs", "node.exe")):
            return True
    return False


def config_tools_present(env):
    if env.get("MCUX_CONFIG_TOOLS_PATH"):
        return True
    root = env.get("BOARDMIG_NXP_ROOT") or PROBE_NXP_ROOT
    return bool(glob.glob(os.path.join(root, "MCUX_CFG_*")))


def probe_findings(is_windows, env):
    """List of (item, why, installer guide section) for what a script can see missing."""
    missing = []
    for module, pip_name in PY_PACKAGES:
        if not module_present(module):
            missing.append(("python package %s" % pip_name,
                            "the skill scripts import it (pip install)", "2.4"))
    code, extensions = code_extensions()
    if not code:
        missing.append(("MCUXpresso for VS Code extension",
                        "the 'code' command was not found, so the extension cannot be checked", "2.1"))
        missing.append(("jlink MCP extension",
                        "the 'code' command was not found, so the extension cannot be checked", "2.6"))
    else:
        if EXT_MCUXPRESSO not in extensions:
            missing.append(("MCUXpresso for VS Code extension",
                            "it provides the mcuxpresso-tools server", "2.1"))
        if EXT_JLINK not in extensions:
            missing.append(("jlink MCP extension", "it provides the jlink server", "2.6"))
    node_missing = not node_present(env)
    if node_missing:
        missing.append(("Node.js", "the jlink MCP server runs on it", "2.5"))
    if is_windows:
        local = env.get("LOCALAPPDATA", "")
        installer = os.path.join(local, "Programs", "MCUXpressoInstaller", "MCUXpressoInstaller.exe")
        jlink_folder = jlink_install_folder(env)
        jlink_missing = not jlink_folder
        cfg_missing = not config_tools_present(env)
        # J-Link: the folder under Program Files is the check (2.2 installs it when there is
        # none). The jlink MCP server only finds a folder without a version in its name by
        # itself, so the user setting jlinkMcp.jlink.installDir has to name the folder (2.8).
        if jlink_missing:
            missing.append(("SEGGER J-Link",
                            "not installed: the jlink MCP server needs it (install it, then set "
                            "%s to its folder)" % JLINK_SETTING, "2.2"))
        else:
            setting, _value = jlink_setting_state(env)
            if setting != "ok":
                missing.append(("SEGGER J-Link setting", jlink_setting_why(setting, jlink_folder),
                                "2.8"))
        if cfg_missing:
            missing.append(("NXP Config Tools", "pin and clock configuration", "2.3"))
        if (jlink_missing or cfg_missing) and not os.path.isfile(installer):
            missing.append(("MCUXpresso Installer", "it installs the items above", "2.3"))
        if node_missing and shutil.which("winget") is None:
            missing.append(("winget", "it installs Node.js", "2.5"))
    return missing


def cmd_probe(argv):
    ap = argparse.ArgumentParser(prog="bm.py probe")
    ap.parse_args(argv)
    is_windows = os.name == "nt"
    env = dict((key, os.environ[key]) for key in PROBE_ENV_KEYS if key in os.environ)
    findings = probe_findings(is_windows, env)
    say("PLATFORM=%s" % ("windows" if is_windows else "other"))
    for item, why, section in findings:
        say("MISSING|%s|%s|%s" % (item, why, section))
    say("AGENT_CHECK|mcuxpresso_listToolchains|call it; if the tool is not available the "
        "mcuxpresso-tools server is missing (installer guide 2.1)")
    say("AGENT_CHECK|mcp__jlink__check_setup|call it; if the tool is not available the jlink "
        "server is missing (installer guide 2.6 and 2.7)")
    say("PROBE_RESULT=%s" % ("missing" if findings else "ok"))
    return EXIT_PROBE_MISSING if findings else 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
COMMANDS = {"env": cmd_env, "build": cmd_build, "run": cmd_run,
            "config": cmd_config, "inputs": cmd_inputs, "probe": cmd_probe}
USAGE = "usage: bm.py {env|probe|build|run|config|inputs} [options]   (see the header of bm.py)"


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        say(__doc__ if argv else USAGE, err=not argv)
        return 0 if argv else 2
    handler = COMMANDS.get(argv[0])
    if handler is None:
        say("bm.py: unknown command '%s'" % argv[0], err=True)
        say(USAGE, err=True)
        return 2
    return handler(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
