#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""installer.py - the read-only checks of the board-migrator-installer skill.

The skill installs the software the board-migrator skill needs. This script only LOOKS: it
installs nothing, writes nothing and changes no setting. The agent installs after the user's yes,
as references/install_guide.md says.

Commands
  probe
      What a script can see is missing: the Python packages, the VS Code extensions of
      MCUXpresso and the jlink server, Node.js, and on Windows SEGGER J-Link (a JLink folder under
      Program Files\\SEGGER, and the VS Code user setting jlinkMcp.jlink.installDir naming it),
      the NXP Config Tools, the MCUXpresso Installer and winget. Prints PLATFORM=,
      MISSING|item|why|installer guide section,
      AGENT_CHECK|tool|how (tools only the agent can test) and PROBE_RESULT=ok|missing.
      Exit 0 ok, 31 something is missing.
  tools
      The build tools: Python 3.8+, Arm GNU compiler, CMake, Ninja or Make, Git.
      Prints TOOL_<name>=ok|missing and TOOLS_RESULT=ok|missing. Exit 0 ok, 30 missing.
  jlink-settings
      What the agent needs to set jlinkMcp.jlink.installDir in the VS Code user settings: the
      newest J-Link folder, the settings file, whether it is plain JSON, the current value and
      the line to offer. Prints JLINK_FOLDER=, SETTINGS_FILE=, SETTINGS_PARSE=ok|missing|not_json,
      SETTING_STATE=ok|unset|wrong|unreadable, SETTING_VALUE= and SETTING_LINE=. It only reads:
      the agent edits the file after the user's yes. Exit 0.
  jlink-path
      The optional PATH line (the jlink MCP server does not need J-Link on PATH once the
      setting names the folder): the newest JLink_V<version> folder, what `where.exe JLink`
      finds, and the line to offer. Prints JLINK_STATE=ok|not_on_path|missing, JLINK_FOLDER=,
      JLINK_ON_PATH= and PATH_LINE=. It never runs the line. Exit 0.

Environment
  BOARDMIG_NXP_ROOT     folder that holds the MCUX_CFG_* Config Tools (probe; default: the NXP
                        folder on drive C)

The probe code is also in board-migrator/scripts/bm.py (a skill is copied alone, so each
skill carries its own copy); tests/test_install_probe.py checks that both report the same.
Standard library only. The syntax is kept simple so that an old Python can still start this file
and report that it is too old.
"""
import argparse
import glob
import importlib.util
import json
import os
import pathlib
import re
import shutil
import subprocess
import sys

EXIT_TOOLS_MISSING = 30
EXIT_PROBE_MISSING = 31
VERSION_TIMEOUT = 20
EXT_MCUXPRESSO = "nxpsemiconductors.mcuxpresso"
EXT_JLINK = "klievan.jlink-mcp"
PY_PACKAGES = (("jsonschema", "jsonschema"), ("pypdf", "pypdf"), ("openpyxl", "openpyxl"),
               ("serial", "pyserial"))
PROBE_NXP_ROOT = r"C:\NXP"
# The only environment variables the probe reads (it never copies the whole environment).
PROBE_ENV_KEYS = ("LOCALAPPDATA", "APPDATA", "ProgramFiles", "ProgramFiles(x86)",
                  "MCUX_CONFIG_TOOLS_PATH", "BOARDMIG_NXP_ROOT")


def say(text="", err=False):
    stream = sys.stderr if err else sys.stdout
    stream.write(text + "\n")
    stream.flush()


# --------------------------------------------------------------------------
# probe (what is missing, with no changes)
# --------------------------------------------------------------------------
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


def probe_env():
    return dict((key, os.environ[key]) for key in PROBE_ENV_KEYS if key in os.environ)


def cmd_probe(argv):
    ap = argparse.ArgumentParser(prog="installer.py probe")
    ap.parse_args(argv)
    is_windows = os.name == "nt"
    findings = probe_findings(is_windows, probe_env())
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
# tools (the build tools)
# --------------------------------------------------------------------------
def cmd_tools(argv):
    ap = argparse.ArgumentParser(prog="installer.py tools")
    ap.parse_args(argv)
    python_ok = sys.version_info >= (3, 8)
    compiler = shutil.which("arm-none-eabi-gcc") is not None
    cmake = shutil.which("cmake") is not None
    generator = shutil.which("ninja") is not None or shutil.which("make") is not None
    git = shutil.which("git") is not None
    rows = (("PYTHON", python_ok), ("ARM_GCC", compiler), ("CMAKE", cmake),
            ("NINJA_OR_MAKE", generator), ("GIT", git))
    for name, ok in rows:
        say("TOOL_%s=%s" % (name, "ok" if ok else "missing"))
    bad = [name for name, ok in rows if not ok]
    say("TOOLS_RESULT=%s" % ("missing" if bad else "ok"))
    return EXIT_TOOLS_MISSING if bad else 0


# --------------------------------------------------------------------------
# jlink-settings and jlink-path (where J-Link is, the setting to offer, the optional PATH line)
# --------------------------------------------------------------------------
def cmd_jlink_settings(argv):
    """What the agent needs to set jlinkMcp.jlink.installDir. Only reads: the agent edits the
    settings file itself, after the user's yes, as references/install_guide.md says."""
    ap = argparse.ArgumentParser(prog="installer.py jlink-settings")
    ap.parse_args(argv)
    env = probe_env()
    folder = jlink_install_folder(env)
    path = vscode_settings_path(env)
    parse, _data = read_vscode_settings(path)
    state, value = jlink_setting_state(env)
    say("JLINK_FOLDER=%s" % folder)
    say("SETTINGS_FILE=%s" % path)
    say("SETTINGS_PARSE=%s" % parse)
    say("SETTING_STATE=%s" % state)
    say("SETTING_VALUE=%s" % value)
    if folder:
        say("SETTING_LINE=%s" % json.dumps({JLINK_SETTING: folder})[1:-1])
    return 0


def cmd_jlink_path(argv):
    """The optional PATH line (other tools may want JLink on PATH; the jlink MCP server does not
    need it once the setting names the folder)."""
    ap = argparse.ArgumentParser(prog="installer.py jlink-path")
    ap.parse_args(argv)
    env = probe_env()
    folders = jlink_folders(env)
    newest = folders[-1] if folders else ""
    on_path = shutil.which("JLink") or shutil.which("JLinkExe") or ""
    if on_path:
        state = "ok"
    else:
        state = "not_on_path" if newest else "missing"
    say("JLINK_STATE=%s" % state)
    say("JLINK_FOLDER=%s" % newest)
    say("JLINK_ON_PATH=%s" % on_path)
    older = bool(newest and on_path and
                 os.path.normcase(os.path.dirname(on_path)) != os.path.normcase(newest))
    if newest and (not on_path or older):
        # newest first, so that it wins over an older J-Link
        say("PATH_LINE=setx PATH \"%s;%%PATH%%\"" % newest)
    if older:
        say("NOTE=`where.exe JLink` finds an older J-Link than the newest installed folder")
    return 0


# --------------------------------------------------------------------------
# main
# --------------------------------------------------------------------------
COMMANDS = {"probe": cmd_probe, "tools": cmd_tools, "jlink-settings": cmd_jlink_settings,
            "jlink-path": cmd_jlink_path}
USAGE = ("usage: installer.py {probe|tools|jlink-settings|jlink-path}   "
         "(see the header of installer.py)")


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or argv[0] in ("-h", "--help", "help"):
        say(__doc__ if argv else USAGE, err=not argv)
        return 0 if argv else 2
    handler = COMMANDS.get(argv[0])
    if handler is None:
        say("installer.py: unknown command '%s'" % argv[0], err=True)
        say(USAGE, err=True)
        return 2
    return handler(argv[1:])


if __name__ == "__main__":
    sys.exit(main())
