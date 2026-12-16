# board-migrator-installer - Install guide for the agent

Use this file when the user asks you to install what the board-migrator skill needs (the slash
command `/board-migrator-installer`, or board-migrator Phase 0 reported something missing).
`python scripts/installer.py probe` runs the probes of section 1 that a script can run and prints
one `MISSING|` line for each item it did not find, with the section of this guide to use. The
tools only you can test (the MCP servers) are its `AGENT_CHECK|` lines. This guide tells you how to
find out what is missing, how to ask the user, how to install it and how to check the result. It
installs tools; it never touches the user's source project or documents, and it needs no workspace
folder, no `migration_config.json` and no journal.

Windows first. On Linux and macOS, report what is missing and give the download links of the
sections below (Git https://git-scm.com/downloads, Python https://www.python.org/downloads/, CMake
https://cmake.org/download/, Ninja https://github.com/ninja-build/ninja/releases, Arm GNU toolchain
https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads, Node.js
https://nodejs.org/en/download, SEGGER J-Link https://www.segger.com/downloads/jlink/, the NXP
marketplace publisher https://marketplace.visualstudio.com/publishers/NXPSemiconductors); do not try
the Windows commands.

## Rules for this guide

1. Probe first, install nothing yet. Show the user ONE list of what is missing and why it is needed.
2. Install only after the user said yes (`AskUserQuestion`). Options: `Install all of it`,
   `Let me choose`, `I will install it myself`. A typed answer is a change request: ask again. A
   `Let me choose` answer is followed by one yes or no question per item.
3. Install one item at a time, then run its check. A failed check is reported, not hidden: say what
   failed, give the manual link and continue with the next item.
4. Use only Bash and the allowed `mcuxpresso-tools` install tools. Never set an environment
   variable without the user's yes. The only files of the user you may edit are their MCP settings
   file (section 2.7: a missing `jlink` or `chipdocs` entry) and their VS Code user settings file
   (section 2.8: the one key `jlinkMcp.jlink.installDir`), each only after their yes, with a backup.
5. Some steps need administrator rights or a sign-in. Hand those back to the user and wait.
6. Keep a list of what you installed and show it at the end (section 4), with the file, the entry
   and the backup of every settings edit.

## 1. Probe (no changes)

Run `python scripts/installer.py probe` and, for the tools you can test, the rows marked with your
own call. Note which fail.

| What | Probe | Missing when |
| --- | --- | --- |
| Python 3.8 or newer | `python --version` | fails or older than 3.8 |
| Python packages | `python -c "import jsonschema, pypdf, openpyxl, serial"` | any ImportError (name the package) |
| MCUXpresso for VS Code extension | `code --list-extensions` and look for `nxpsemiconductors.mcuxpresso` | not listed, or `code` not found |
| `mcuxpresso-tools` MCP server | call `mcuxpresso_listToolchains` | the tool is not available |
| Arm GNU toolchain, CMake, Ninja or Make, Git | `python scripts/installer.py tools` | `TOOLS_RESULT=missing` |
| NXP Config Tools | look for a `MCUX_CFG_*` folder under `C:\NXP` (the probe does it) | no folder |
| SEGGER J-Link | a folder `C:\Program Files\SEGGER\JLink_V<version>` with `JLink.exe` (the newest counts), and the VS Code user setting `jlinkMcp.jlink.installDir` naming it. The `jlink` MCP server finds a folder without a version in its name by itself, nothing else, and it needs no PATH once the setting is set; `python scripts/installer.py jlink-settings` prints the folder, the settings file and the line to add | no such folder (2.2), or the setting is empty or names a folder without `JLink.exe` (2.8) |
| Node.js | `node --version`, or the file `C:\Program Files\nodejs\node.exe` (the probe does both) | `node` fails and the file is not there |
| `jlink` MCP extension | `code --list-extensions` and look for `klievan.jlink-mcp` | not listed |
| `jlink` MCP server | call `mcp__jlink__check_setup` | the tool is not available (after a reload of VS Code, if the extension was just installed) |
| `chipdocs` MCP server | the server is not available to you | no `mcp__chipdocs__*` tool is available |
| MCUXpresso Installer | PowerShell: `Test-Path "$env:LOCALAPPDATA\Programs\MCUXpressoInstaller\MCUXpressoInstaller.exe"`; its build is in `buildnumber.txt` in the same folder | `False` |
| winget | `winget --version` | fails |

## 2. Install, in this order

The order matters: the extension comes first, because it provides the `mcuxpresso-tools` server that
installs the rest.

### 2.1 MCUXpresso for VS Code extension

After the user's yes: `code --install-extension NXPSemiconductors.mcuxpresso`. Check:
`code --list-extensions` lists `nxpsemiconductors.mcuxpresso`. The `mcuxpresso-tools` server starts
only after VS Code is reloaded: tell the user to reload the window (or restart VS Code) and to run
`/board-migrator-installer` again. Then STOP. Nothing is lost: the probe finds out again what is
still missing.

If `code` is not found, report it and give the marketplace link of the NXP publisher:
https://marketplace.visualstudio.com/publishers/NXPSemiconductors

### 2.2 Build tools and debug support, through the installer command line

The NXP MCUXpresso Installer installs from the command line without its window (the VS Code
extension does the same). It needs no server and no extension, so it works even when the
`mcuxpresso-tools` server is not available. After the user's yes, install one package at a time,
in this order, and only the ones the probe found missing:

| Package (`-p` name) | What it installs | When |
| --- | --- | --- |
| `MCUXpresso SDK Developer` | Arm GNU toolchain and add-ons, CMake, Git, MCUXpresso for VS Code, the MCUXpresso SDK Python environment, Ninja, Visual Studio Code | compiler, CMake, Ninja or Git missing |
| `Standalone Toolchain Add-ons` | the Arm GNU toolchain add-ons on their own | add-ons missing, and the package above is not installed |
| `LinkServer` | LinkServer and the additional NXP debugger support | LinkServer missing |
| `SEGGER J-Link` | the SEGGER J-Link software and the additional NXP debugger support | there is no `JLink_V<version>` folder under `C:\Program Files\SEGGER` |

The command (PowerShell; the `-p` value is the package name of the table):

```powershell
$mi = "$env:LOCALAPPDATA\Programs\MCUXpressoInstaller\MCUXpressoInstaller.exe"
Remove-Item Env:ELECTRON_RUN_AS_NODE -ErrorAction SilentlyContinue
& $mi install --dump "$env:TEMP\mcux_install.json" -p "MCUXpresso SDK Developer"
```

How to run it:

- If it prints `Another instance of the application is currently open` (exit code 3), the Installer
  window (or another install) is open: ask the user to close it, then run the command again. Never
  end the Installer process yourself.
- A package takes minutes (the Config Tools took 3.5 minutes). Run it with a long time limit, or in
  the background with the output in a log file, and read the log until it says
  `Finished executing`. Do not start a second install while one runs.
- The Installer asks Windows for administrator rights by itself ("Executing and elevating"). Tell
  the user before you start that a Windows prompt may appear and that they have to accept it (rule
  5). If nothing happens for a few minutes, ask them to look for a background window (the NXP license
  agreement or the Windows prompt).
- You never edit PATH yourself: the Installer does what it does, and section 2.8 covers the rest.

Check: read `%TEMP%\mcux_install.json`. It lists each component with `exitCode` (0 is success) and
`envUpdate`. A component with another exit code failed: report it with the manual link and go on.
When any component has `envUpdate` set to `true`, tell the user to open a new shell (and to reload
VS Code) before the tools are found. Then run `python scripts/installer.py tools`
(`TOOLS_RESULT=ok`) and, when the server is available, `mcuxpresso_listToolchains` and
`mcuxpresso_listDebugProbes`. For the two debugger packages check the folder first, because neither
one changes PATH (`envUpdate` is `false`): SEGGER J-Link adds
`C:\Program Files\SEGGER\JLink_V<version>` (V980 for 9.80) and LinkServer adds
`C:\NXP\LinkServer_<version>\LinkServer.exe`. For J-Link the folder is not the end: the
`jlink` MCP server finds a J-Link folder without a version in its name by itself, and this one has a
version in its name. So an install of J-Link is not finished until section 2.8 has set the VS Code
setting `jlinkMcp.jlink.installDir` (after the user's yes). PATH is not needed for it. The
`MCUXpresso SDK Developer` package also installs the MCUXpresso for VS Code extension: if it was missing, the reload of
section 2.1 is still needed before the `mcuxpresso-tools` server starts.

Tested with the Installer build 26.06.135 (the file `buildnumber.txt` next to the program tells the
build). Real installs were run for `SEGGER J-Link` (69 s), `LinkServer` (111 s) and
`MCUXpresso Configuration Tools` (214 s): all three ended with exit code 0 and no PATH change. The
other two packages were not run. If the command is not known (an older build), use 2.3.

Other ways, only when the command line failed or the user asks:

- With the `mcuxpresso-tools` server: `mcuxpresso_installDependencies` with `SDK Developer` (the
  first package of the table), or `mcuxpresso_installToolchain` with `Arm GNU Toolchain` when only
  the compiler is missing, or `mcuxpresso_installDependencies` with `Debug Support` for the debugger
  software. These run the same Installer.

### 2.3 NXP Config Tools, and the window of the Installer as the last resort

The NXP Config Tools are the package `MCUXpresso Configuration Tools` (the server has no install
type for them). After the user's yes, install it with the same command as 2.2:

```powershell
& $mi install --dump "$env:TEMP\mcux_install.json" -p "MCUXpresso Configuration Tools"
```

Run it and read the file as in 2.2. Check: a folder `C:\NXP\MCUX_CFG_<version>` exists (the dump
names the version) and `python scripts/installer.py probe` no longer lists `NXP Config Tools`. The
Installer sets no environment variable for it: section 2.8 does, only after a yes.

When the command line cannot be used (an older Installer, or the user wants to choose in the
window), start the window for the user (PowerShell, after their yes):

`Start-Process "$env:LOCALAPPDATA\Programs\MCUXpressoInstaller\MCUXpressoInstaller.exe"`

Then ask the user to tick what is missing: MCUXpresso SDK Developer, Standalone Toolchain Add-ons,
LinkServer, SEGGER J-Link, MCUXpresso Configuration Tools. Wait until the user says it is done,
then run the checks of section 1 again.

If the Installer is not on the machine, you cannot install it: give the user this link and wait:
https://www.nxp.com/design/design-center/software/development-software/mcuxpresso-software-and-tools-/mcuxpresso-installer:MCUXPRESSO-INSTALLER
Never download or run an installer from any other place.

### 2.4 Python packages

After the user's yes, from the folder of this skill (the same place `scripts/installer.py` is run
from; the paths are the same in the repository and in the release package):

- `pip install -r ../board-migrator/scripts/requirements.txt` (`jsonschema`, `pypdf`, `openpyxl`).
- `pip install -r ../mcu-runtime-debug/scripts/requirements.txt` (`pyserial`, for the serial
  console capture of `mcu-runtime-debug`). Skip it when that skill folder is not next to this one
  and report it.

Install only the file whose package the probe found missing. Check: the import probe of section 1
passes. Python itself is never installed by you: report it with the link
https://www.python.org/downloads/ (the user ticks "Add python.exe to PATH").

### 2.5 Node.js

After the user's yes, and only when `winget --version` works:
`winget install OpenJS.NodeJS.LTS --accept-package-agreements --accept-source-agreements`. Without
winget, report it with the link https://nodejs.org/en/download (LTS). It is needed only by the
`jlink` MCP server.

The installer is an MSI that asks for administrator rights, so a window (UAC and then the Node.js
setup) opens and waits for the user. From a shell that cannot show it, winget may print
"The installer will request to run as administrator" and then fail with an error such as
`0x8007029c` while that window is still open and the install goes on. An error of winget, or a
`node` that is not found right after it, is therefore NOT a failed install yet. Do this:

1. Do not say "failed". Tell the user a Node.js setup window may be open and has to be finished
   (UAC prompt, then Next and Install).
2. Ask (`AskUserQuestion`): `The Node.js installer finished`, `The window did not appear`,
   `I will install it myself`. A typed answer is a change request: ask again.
3. After `The Node.js installer finished`, check in a shell with a rebuilt PATH, in PowerShell:
   `$env:Path=[Environment]::GetEnvironmentVariable('Path','Machine')+';'+[Environment]::GetEnvironmentVariable('Path','User'); node --version; Test-Path "C:\Program Files\nodejs\node.exe"`.
   `node --version` works: installed. `node` is not found but the file is there: installed, and
   VS Code has to be closed and opened again before it sees `node` (the `jlink` server starts
   from the PATH of VS Code). The file is not there: only now report it as failed, with the
   link https://nodejs.org/en/download.
4. After `The window did not appear`, report it as failed with the same link and continue.

### 2.6 The `jlink` MCP extension

After the user's yes: `code --install-extension Klievan.jlink-mcp`. Check `code --list-extensions`.
The host should find the server by itself (GitHub Copilot does): tell the user to reload VS Code
(as in 2.1) and to run `/board-migrator-installer` again, then STOP. After the reload the probe row
of the `jlink` MCP server decides: if `mcp__jlink__check_setup` answers, this item is done. If the
tool is still not available, go to 2.7.

### 2.7 Adding a missing MCP server to the user's MCP settings

Only when the probe still shows that the `jlink` or `chipdocs` tools are not available (for
`jlink`: after its extension is installed and VS Code was reloaded). A host that finds the server
by itself needs nothing from this section. You may add these two entries and nothing else: never
`mcuxpresso-tools` (it comes with its extension), never another server, never a secret or a token.

1. Which file. You know the host you run in:
   - GitHub Copilot in VS Code: the user profile file `%APPDATA%\Code\User\mcp.json`, entries under
     `servers`. For another profile or VS Code Insiders the path differs: ask the user for it (the
     VS Code command "MCP: Open User Configuration" opens it).
   - Any other host: edit nothing. Show the entry below and let the user add it to the MCP
     settings of that host.
2. The entry.
   - `chipdocs` for Copilot: `"chipdocs": { "url": "https://mcp.gw.ext.nxp.com/mcp", "type": "http" }`
   - `jlink` for Copilot: `"jlink": { "type": "stdio", "command": "node", "args": ["<standalone.js>"] }`
   - `<standalone.js>` is the real file of the installed extension:
     `%USERPROFILE%\.vscode\extensions\klievan.jlink-mcp-<version>\out\mcp\standalone.js`, where
     `<version>` comes from `code --list-extensions --show-versions`. Check that the file exists and
     write the absolute path with doubled backslashes (JSON).
3. Ask (`AskUserQuestion`), naming the file and showing the exact entry. Options: `Add it`,
   `I will add it myself`. A typed answer is a change request: ask again.
4. After the yes:
   - Copy the file to `<file>.bak-<yyyymmdd-hhmmss>` first. Never overwrite an older backup.
   - Read the file and parse it as plain JSON. If it does not parse (a VS Code `mcp.json` may hold
     comments) or the top-level key is not an object, do NOT edit: show the entry and stop.
   - If an entry with that name already exists, do not change it. Tell the user it exists and that it
     may be disabled or waiting for a sign-in (the list of MCP servers shows it).
   - If the file does not exist, create it with only the top-level key and this one entry.
   - Add only that one key. Every other entry and key stays as it is. Write the file back with
     2-space indentation and tell the user that the layout of the file may have changed.
5. Check: read the file again; it must parse and hold the entry. If the check fails, restore the
   backup and report it.
6. Tell the user where the backup is and to reload VS Code (as in 2.1). For `chipdocs` the user also
   signs in themselves (section 3 has the link): you cannot. Then STOP; `/board-migrator-installer`
   probes again after the reload.

### 2.8 The J-Link setting, and environment variables

#### The `jlinkMcp.jlink.installDir` setting

Only when the probe lists `SEGGER J-Link setting`. The `jlink` MCP server finds a J-Link folder
without a version in its name (`C:\Program Files\SEGGER\JLink`) by itself, but the MCUXpresso
Installer puts J-Link in `C:\Program Files\SEGGER\JLink_V<version>`, so the server does not find it.
The VS Code user setting `jlinkMcp.jlink.installDir` names the folder and fixes that. J-Link does not
have to be on PATH for it: the server starts J-Link from PATH only when the setting is empty, and
the PATH it sees is the one the VS Code process had when it started.

1. Which file. The user settings file of VS Code, `%APPDATA%\Code\User\settings.json`.
   `python scripts/installer.py jlink-settings` prints it as `SETTINGS_FILE=`, the newest J-Link
   folder as `JLINK_FOLDER=` and the line to add as `SETTING_LINE=`.
   - Another profile or VS Code Insiders: the path differs, so ask the user for it (the VS Code
     command "Preferences: Open User Settings (JSON)" opens it).
   - A host that is not VS Code: edit nothing. Show the setting, and tell the user that the
     environment variable `JLINK_INSTALL_DIR` does the same for a server entry of their own.
2. Ask (`AskUserQuestion`), naming the file and showing the exact line. Options: `Add it`,
   `I will add it myself`. A typed answer is a change request: ask again.
3. After the yes:
   - Copy the file to `<file>.bak-<yyyymmdd-hhmmss>` first. Never overwrite an older backup.
   - Read the file and parse it as plain JSON. `SETTINGS_PARSE=not_json` means it holds comments (VS
     Code allows them) or is not an object: do NOT edit, show the line and stop.
   - If the setting already names a folder that holds `JLink.exe` (`SETTING_STATE=ok`), do not
     change it. If it names a folder without `JLink.exe` (`SETTING_STATE=wrong`), show the old and the
     new value and ask again before you replace it.
   - If the file does not exist, create it with only this one key.
   - Add only that one key, with the J-Link folder as the value (backslashes doubled, as the
     `SETTING_LINE=` shows). Every other key stays as it is. Write the file back with 2-space
     indentation and tell the user that the layout of the file may have changed.
4. Check: read the file again; it must parse and hold the key, and
   `python scripts/installer.py probe` no longer lists `SEGGER J-Link setting`. If the check fails,
   restore the backup and report it.
5. Tell the user where the backup is and to reload the VS Code window (as in 2.1): the server reads
   the setting when it starts. A full restart of VS Code is not needed for this. Then STOP: the next
   run probes again, and `mcp__jlink__check_setup` should find J-Link.

#### Environment variables (optional)

The `jlink` MCP server needs none of these. Offer them only when the probes show that a tool is
installed but not found, or when the user wants J-Link on PATH for other tools. Show the `setx`
commands below with the real paths you found, and run them only after the user's yes (or, when the
user prefers, let them add the folder to PATH themselves). `python scripts/installer.py jlink-path`
prints the newest J-Link folder and the J-Link line. The user has to open a new shell afterwards.
After a PATH or variable change, VS Code itself must be closed completely and opened again (not
"Reload Window"): the MCP servers inherit their environment from the VS Code process. Then
`where.exe JLink` in a new terminal confirms the J-Link entry (in PowerShell `where` alone is another
command, so type `where.exe`).

- `setx PATH "$env:PATH;<toolchain folder>\bin"` (the `bin` folder of the Arm GNU toolchain)
- `setx ARMGCC_DIR "<toolchain folder>"` (the toolchain root, not its `bin` folder)
- `setx PATH "C:\Program Files\SEGGER\JLink_V<version>;$env:PATH"` (optional, for other tools that
  run `JLink.exe` from a shell: the MCUXpresso Installer does not add J-Link to PATH. Use the real
  folder, the newest `JLink_V<version>` under `C:\Program Files\SEGGER`, and put it first so that it
  wins over an older J-Link)
- `setx MCUX_CONFIG_TOOLS_PATH "<NXP Config Tools folder>"` and
  `setx MCUX_CONFIG_TOOLS_VERSION "<version>"`, for example `C:\NXP\MCUX_CFG_26.06` and `26.06`

The MCUXpresso Installer puts the toolchain under `%USERPROFILE%\.mcuxpressotools`.

## 3. What you never do

- Sign in to the `chipdocs` MCP server for the user: it needs their own NXP sign-in. After you added
  the entry (2.7), tell them to sign in; the instructions are at
  https://community.nxp.com/t5/Agentic-AI-Development/Getting-Started-MCP-Server-for-Documentation/ta-p/2415278
  (the sign-in has to be repeated every day or at every start of VS Code; an error in the list of
  MCP servers means the server asks for it).
- Install Python, or an installer you cannot find.
- Edit any file of the user except their MCP settings file (2.7) and the one key
  `jlinkMcp.jlink.installDir` of their VS Code user settings (2.8), edit the user's PATH by
  hand, or run a command that needs administrator rights yourself. (The Installer of 2.2 asks
  Windows for them by itself, after the user's yes, and the user accepts the Windows prompt.)
- Install anything the user said no to, or install a second time after a failed check without asking.

## 4. When you are done

Run `python scripts/installer.py probe` and `python scripts/installer.py tools` once more and show
the user the list: installed, still missing, and what they have to do themselves (a reload of the
VS Code window, a sign-in, an optional PATH line). Then tell them to open the folder of their
migration project and run `/board-migrator`. Python and the compiler, CMake and Ninja or Make are
the items the migration cannot go without.
