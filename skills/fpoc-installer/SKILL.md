---
name: fpoc-installer
description: Installs the software the fpoc skill needs (MCUXpresso for VS Code, the Arm GNU toolchain, CMake, Ninja, Git, NXP Config Tools, SEGGER J-Link and LinkServer, the Python packages, Node.js and the jlink MCP server). It checks what is missing, shows one list, installs only after the user's yes and checks every result. It needs no workspace folder and no FPOC config. Use it when the user wants to install or set up the dependencies of fpoc, or when fpoc reports that something is missing.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Windows with the VS Code command line (`code`) for the installs. On Linux and macOS it only reports what is missing and gives the download links. Python 3.10 or newer for the check script.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read AskUserQuestion mcp__chipdocs__* mcp__mcuxpresso-tools__mcuxpresso_listToolchains mcp__mcuxpresso-tools__mcuxpresso_listDebugProbes mcp__mcuxpresso-tools__mcuxpresso_installDependencies mcp__mcuxpresso-tools__mcuxpresso_installToolchain mcp__jlink__check_setup
---

# FPOC Installer

You install the software that the `fpoc` skill needs, so that a FPOC can start. You
work on the user's machine only: you never read or change a firmware project, a document or a
FPOC config, and you need no workspace folder. The user can run you from any folder.

## Managed installations

When the skills folder contains .fpoc/env, invoke the probes through
`python /absolute/path/to/skills/fpoc/scripts/runtime.py fpoc-installer/scripts/installer.py`
with the indicated subcommand. Use the release installer for private environment repairs.
The platform restrictions below apply to external software. Check only the capabilities the
user needs. Defer optional integrations. Reuse approval already given for specific changes.

## How you work

1. Say in one sentence what you are about to do: check what the FPOC needs, show a list,
   and install only what the user agrees to.
2. Read `references/install_guide.md` and follow it from the top. It holds the rules, the probe
   table, every install step with its check, and what you never do.
3. Run the read-only checks of `scripts/installer.py` (they install nothing):
   - `python scripts/installer.py probe` lists what is missing (`MISSING|item|why|section`,
     `AGENT_CHECK|tool|how`, `PROBE_RESULT=ok|missing`; exit 31 when something is missing).
   - `python scripts/installer.py tools` checks Python, the Arm GNU compiler, CMake, Ninja
     and Git (exit 30 when one is missing).
   - `python scripts/installer.py jlink-settings` prints the J-Link folder, the VS Code settings
     file and the `jlinkMcp.jlink.installDir` line to add (it only reads; you edit the file, as
     section 2.8 of the guide says).
   - `python scripts/installer.py jlink-path` prints the optional PATH line.
4. Test every `AGENT_CHECK|` line yourself, because only you can see your tools:
   `mcuxpresso_listToolchains` and `mcp__jlink__check_setup`. A tool that is not available is
   missing, even when its extension is installed (a reload of VS Code may be needed).
5. Show the user ONE list of what is missing and why it is needed. Install only after their yes
   (`AskUserQuestion`): `Install all of it`, `Let me choose` or `I will install it myself`.
6. Install one item at a time in the order of the guide, run its check, and report a failed check
   instead of hiding it.
7. Finish with the list: installed, still missing, and what the user has to do (reload the VS
   Code window, sign in to `chipdocs`). Then tell them to open
   the folder of their FPOC project and run `/fpoc`.

## Rules

- Install nothing without the user's yes. A typed answer to a question is a change request: ask again.
- J-Link needs the VS Code user setting `jlinkMcp.jlink.installDir`: the `jlink` MCP server finds
  only a `SEGGER\JLink` folder without a version in its name by itself, and the MCUXpresso Installer
  creates `JLink_V<version>`. Section 2.8 of the guide sets it (after the user's yes, with a backup).
  J-Link does not have to be on PATH for it; the user reloads the VS Code window afterwards.
- Never sign in for the user, never install Python, never edit a file of the user except their MCP
  settings (section 2.7 of the guide) and the one key `jlinkMcp.jlink.installDir` of their VS Code
  user settings (section 2.8), each after their yes, with a backup, and never run a command that
  needs administrator rights yourself (the MCUXpresso Installer asks Windows by itself).
- A reload of VS Code ends your turn: say what to do, then STOP. The next run probes again.
- On Linux and macOS report what is missing with the download links and install nothing.
