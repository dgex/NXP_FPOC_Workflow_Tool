# Board Migrator - Installation guide

This guide installs everything Board Migrator needs by hand. The quick way is in the README: open
your migration folder in VS Code, tell the agent where the zip is, and let it install the skills and
the missing tools (it asks before every install). Use this guide when you prefer to install by hand,
or when the agent cannot do a step for you.

The guide is Windows-first. Paths such as `skills/board-migrator/scripts/bm.py` start at the top
folder of the unzipped release package. The `skills` folder holds the seven
skill folders. After section 7 the same skill folders sit in your harness skills folder, and a
script is then run from there instead.

The agent has its own, shorter copy of the install steps in its own skill,
`board-migrator-installer` (`skills/board-migrator-installer/references/install_guide.md`). You start
it with `/board-migrator-installer` (it needs no workspace folder). It follows that file when it
installs a missing tool for you.

---

## 1. Prerequisites at a glance

| Dependency | Why it is needed | Required? |
| --- | --- | --- |
| Git | Shared lesson memory (needs SSH access to your team's knowledge repository) | Required |
| Python 3.8 or newer | Runs the skill's helper scripts (env check, config/layer parsing) | Required |
| ARM GCC (`arm-none-eabi-gcc`) | Compiles the generated NXP project | Required |
| CMake | Build-system generator used by the EVK SDK | Required |
| Ninja (or Make) | Build backend | Required |
| Node.js (LTS) + npm | Runs the `jlink` MCP server | Required for flash/debug |
| NXP Config Tools | Pin/clock generation (pin-clock-config sub-skill) | Required for pin/clock gen |
| SEGGER J-Link software | Probe drivers/DLL behind the jlink MCP server | Required for flash/debug |
| `jlink` MCP server | Flash + runtime fault triage (mcu-runtime-debug) | Required for flash/debug |
| `chipdocs` MCP server | Read-only NXP board/MCU/peripheral reference lookup | Recommended |
| MCUXpresso for VS Code extension (`mcuxpresso-tools` MCP server) | SDK registration, toolchain and probe discovery, project scaffold, flash and analysis | Recommended (the run continues without it, but Phase 5 may need hand-written build files) |
| pyserial (`pip install pyserial`) | UART/VCOM debug-console capture | Required for serial log |
| jsonschema (`pip install jsonschema`) | Schema check of the layer map, manifest, pin_info and config (`validate_artifact.py`) | Recommended (the validator fails with an install hint if missing) |
| pypdf (`pip install pypdf`) | Reads PDF files for the page index of your documents (`bm.py inputs build`) | Required when you give PDF documents |
| openpyxl (`pip install openpyxl`) | Reads XLSX bills of materials (`bm.py inputs tables build`) | Optional: only for an XLSX BOM |

The packages are listed in one `requirements.txt` per skill, next to its scripts:
`skills/board-migrator/scripts/requirements.txt` (jsonschema, pypdf, openpyxl) and
`skills/mcu-runtime-debug/scripts/requirements.txt` (pyserial). Section 2a has the commands.

The bundled preflight check (`python skills/board-migrator/scripts/bm.py env`; `scripts/check_env.bat`
and `scripts/check_env.sh` are thin wrappers around it) hard-requires only the core build toolchain:
Python, ARM GCC, CMake, and Ninja (or Make). The rest are needed for the flash/debug and
pin/clock-generation phases.

---

## 2. Install the build dependencies

### 2a. Download the installers (recommended)

Install each tool with its Windows installer. Run only the ones you are missing.

| Tool | Installer |
| --- | --- |
| Git | https://git-scm.com/downloads |
| Python 3 | https://www.python.org/downloads/ (tick "Add python.exe to PATH") |
| CMake | https://cmake.org/download/ |
| Ninja | https://github.com/ninja-build/ninja/releases |
| ARM GCC (`arm-none-eabi-gcc`) | https://developer.arm.com/downloads/-/arm-gnu-toolchain-downloads |
| Node.js (LTS) | https://nodejs.org/en/download |
| SEGGER J-Link software | https://www.segger.com/downloads/jlink/ |

> Already have MCUXpresso for VS Code / MCUXpresso Tools installed? The ARM GCC toolchain, CMake
> and Ninja may already be on disk under your user profile (the MCUXpresso Installer puts them
> there), in which case you can SKIP installing them and just point PATH / `ARMGCC_DIR` at them
> (see section 3). MCUXpresso Installer:
> https://www.nxp.com/design/design-center/software/development-software/mcuxpresso-software-and-tools-/mcuxpresso-installer:MCUXPRESSO-INSTALLER
> A typical location is:
>
> ```
> C:\Users\<your_id>\.mcuxpressotools\arm-gnu-toolchain-14.2.rel1-mingw-w64-x86_64-arm-none-eabi\bin
> ```

Then install the Python dependencies. Each skill that needs a package has its own `requirements.txt`
in its `scripts` folder (jsonschema is used by the artifact validator, pypdf to read your PDF
documents, openpyxl to read XLSX bills of materials, pyserial by the serial debug-console capture).
Run these from the top folder of the package:

```powershell
pip install -r skills/board-migrator/scripts/requirements.txt
pip install -r skills/mcu-runtime-debug/scripts/requirements.txt
```

Install the second file only when you use `mcu-runtime-debug`.

### 2b. Backup: install with Chocolatey

If you prefer a package manager, or an installer above does not work for you, use Chocolatey.

Open an ELEVATED PowerShell (Run as administrator) and run the official install command
(https://chocolatey.org/install):

```powershell
Set-ExecutionPolicy Bypass -Scope Process -Force; `
[System.Net.ServicePointManager]::SecurityProtocol = 3072; `
iex ((New-Object System.Net.WebClient).DownloadString('https://community.chocolatey.org/install.ps1'))
```

Close and reopen the shell afterward so `choco` is on PATH. Verify:

```powershell
choco --version
```

The packages are SEPARATE commands so you can run only the ones you are missing. Chocolatey is
idempotent - re-running a line for an already-installed package is a safe no-op. Run them in the
elevated shell:

```powershell
choco install -y git
choco install -y python
choco install -y cmake
choco install -y ninja
choco install -y gcc-arm-embedded
choco install -y nodejs-lts
```

(If the MCUXpresso Tools toolchain is already on disk, you can SKIP
`choco install -y gcc-arm-embedded`; see the note in 2a.)

### 2c. Verify

Close and reopen the shell so PATH picks up the new tools, then verify each:

```powershell
git --version
python --version
arm-none-eabi-gcc --version
cmake --version
ninja --version
node --version
npm --version
```

### 2d. Or let the agent install what is missing

Run `/board-migrator-installer` and the agent installs what is missing for you. It follows
`skills/board-migrator-installer/references/install_guide.md`: it checks what is missing, shows you
one list, installs only after you say yes, and checks every result. You can always decline and
install a tool yourself. It needs no workspace folder and no migration config, so you can run it
before you prepare your project.

The check it runs installs nothing
(`python skills\board-migrator-installer\scripts\installer.py probe`; exit code 31 means something is
missing). `/board-migrator` starts every run with the same kind of check
(`python skills\board-migrator\scripts\bm.py probe`), records the result in its journal and, when
something is missing, tells you to run `/board-migrator-installer`. Phase 0 cannot end without that
record.

The one thing it cannot do is install the MCUXpresso Installer itself: get it once from
[the MCUXpresso Installer page](https://www.nxp.com/design/design-center/software/development-software/mcuxpresso-software-and-tools-/mcuxpresso-installer:MCUXPRESSO-INSTALLER)
(build 26.06 or newer). The Installer has a command line that installs without its window, and the
agent uses it for five packages:

1. **MCUXpresso SDK Developer** - Arm GNU toolchain and add-ons, CMake, Git, MCUXpresso for VS Code, the
   MCUXpresso SDK Python environment, Ninja and Visual Studio Code.
2. **Standalone Toolchain Add-ons** - the Arm GNU toolchain add-ons on their own.
3. **LinkServer** - additional NXP debugger support and LinkServer.
4. **SEGGER J-Link** - additional NXP debugger support and the SEGGER J-Link software.
5. **MCUXpresso Configuration Tools** - the NXP Config Tools.

You can run the same command yourself (PowerShell), one package at a time. A package takes a few
minutes, Windows asks for administrator rights, and the Installer window must be closed first:

```powershell
$mi = "$env:LOCALAPPDATA\Programs\MCUXpressoInstaller\MCUXpressoInstaller.exe"
& $mi install --dump "$env:TEMP\mcux_install.json" -p "MCUXpresso Configuration Tools"
```

Use the package names above for `-p`. The file named after `--dump` lists every installed component
with its `exitCode` (0 is success) and `envUpdate`; when `envUpdate` is `true`, open a new shell
before you use the tools. If the command line is not available in your build, start the Installer
window and tick the same packages.

What the agent does for each part of this guide, always after your yes:

| What is missing | What the agent does |
| --- | --- |
| MCUXpresso for VS Code extension | `code --install-extension NXPSemiconductors.mcuxpresso`, then asks you to reload VS Code (it provides the `mcuxpresso-tools` server used by the other tools) |
| Packages 1 to 4 (build tools, LinkServer, SEGGER software) | Runs the Installer command line for the missing package, one at a time. The `mcuxpresso-tools` server (`SDK Developer` and `Debug Support`) is the second choice |
| NXP Config Tools | Runs the Installer command line for `MCUXpresso Configuration Tools` and checks for the `C:\NXP\MCUX_CFG_<version>` folder |
| J-Link installed, but the VS Code setting `jlinkMcp.jlink.installDir` is not set | Offers to add that one setting to your VS Code user settings (`settings.json`). After your yes it makes a backup of the file first, adds only that key, with the newest `C:\Program Files\SEGGER\JLink_V<version>` folder as its value, and asks you to reload the VS Code window. The `jlink` MCP server finds only a J-Link folder without a version in its name by itself, so without the setting it does not find the installed J-Link (section 5a) |
| The command line fails or is not available | Starts the MCUXpresso Installer window and asks you to tick the missing packages |
| Python packages | `pip install -r scripts/requirements.txt` for `board-migrator`, and the file of `mcu-runtime-debug` for `pyserial` |
| Node.js | `winget install OpenJS.NodeJS.LTS` when `winget` is on the machine, otherwise a link. The setup window (UAC, then the Node.js installer) waits for you: finish it. If winget prints an error such as `0x8007029c` meanwhile, the install may still go through, so the agent asks you before it calls it failed, and then checks `node.exe` under `C:\Program Files\nodejs`. VS Code has to be closed and opened again before it sees `node` |
| `jlink` MCP server | `code --install-extension Klievan.jlink-mcp`, then asks you to reload VS Code. Your agent should find the server by itself |
| `jlink` or `chipdocs` server still not found | Offers to add the entry to your MCP settings file (GitHub Copilot: your user `mcp.json`; for any other agent it shows you the entry and you add it yourself). After your yes it makes a backup of the file first, adds only that one entry and asks you to reload VS Code. If you say no, section 5d is the sample to copy |

What it never does: install Python, sign in to `chipdocs` for you (section 5b), change anything in your
MCP settings except the one missing entry described above, change anything in your VS Code user settings
except the one `jlinkMcp.jlink.installDir` key, or accept a Windows administrator prompt for
you (the Installer asks for it and you accept it). It tells you what is left for you. It works on
Windows; on Linux and macOS it only reports what is missing.

---

## 3. Set the environment variables

Some tools need to be on `PATH`, and the SDK build looks for a couple of specific variables. Set
these once with `setx` (which writes them for NEW shells - reopen the shell afterward), or set them
per-session inside the JSON config's `env`/`tools` blocks (the README describes the config).

- **ARM GCC on `PATH`** - the compiler's `bin` directory must be reachable. If the installer or
  `choco install -y gcc-arm-embedded` added it, it is already on PATH. If instead you are reusing
  the MCUXpresso Tools toolchain, add its `bin` to PATH (adjust the version folder and `<your_id>`):

  ```powershell
  setx PATH "$env:PATH;C:\Users\<your_id>\.mcuxpressotools\arm-gnu-toolchain-14.2.rel1-mingw-w64-x86_64-arm-none-eabi\bin"
  ```

- **`ARMGCC_DIR`** - the EVK SDK's ARM GCC build expects this to point at the toolchain ROOT (the
  folder that CONTAINS `bin`, not `bin` itself):

  ```powershell
  setx ARMGCC_DIR "C:\Users\<your_id>\.mcuxpressotools\arm-gnu-toolchain-14.2.rel1-mingw-w64-x86_64-arm-none-eabi"
  ```

- **SEGGER J-Link on `PATH` (optional)** - only for other tools that run `JLink.exe` or
  `JLinkGDBServerCL.exe` from a shell. The jlink MCP server does not need it: it finds J-Link through
  the VS Code setting `jlinkMcp.jlink.installDir` (section 5a). The MCUXpresso Installer installs
  J-Link into a versioned folder and does NOT add it to `PATH`. Use the real folder (the newest
  `JLink_V<version>` under `C:\Program Files\SEGGER`) and put it first, so that it wins over an
  older J-Link:

  ```powershell
  setx PATH "C:\Program Files\SEGGER\JLink_V<version>;$env:PATH"
  ```

- **`MCUX_CONFIG_TOOLS_PATH`** - for NXP Config Tools (see section 4).

Reopen the shell after any `setx`, and close VS Code completely and open it again (not "Reload
Window"): the MCP servers inherit their environment from the VS Code process. Confirm the
toolchain resolves:

```powershell
where.exe arm-none-eabi-gcc
echo %ARMGCC_DIR%
where.exe JLink
```

### Verify with the preflight check

From the top folder of the package, run the bundled environment check and confirm it prints
`ENV_CHECK_RESULT=ok`:

```powershell
python skills\board-migrator\scripts\bm.py env
```

Exit code 0 (`ENV_CHECK_RESULT=ok`) means the core build toolchain is ready. Exit code 30
(`ENV_CHECK_RESULT=fail`) lists the missing essential tools.

---

## 4. Install the NXP tooling

- **NXP Config Tools** - required by the `pin-clock-config` sub-skill to generate `pin_mux.*` and
  `clock_config.*`. Install it with the MCUXpresso Installer (or standalone, or via the
  MCUXpresso for VS Code extension):
  https://www.nxp.com/design/design-center/software/development-software/mcuxpresso-software-and-tools-/mcuxpresso-installer:MCUXPRESSO-INSTALLER
  The sub-skill scans `C:\NXP` and `C:\Program Files\NXP` (Linux: `/opt/nxp`, `~/nxp`) for
  `MCUX_CFG_<version>` folders and uses the NEWEST one; the run report names the version used.
  To pin a specific install or version, set an environment variable (or the `tools.config_tools_path`
  config value):

  ```powershell
  setx MCUX_CONFIG_TOOLS_PATH "C:\NXP\MCUX_CFG_26.06"
  setx MCUX_CONFIG_TOOLS_VERSION "26.06"
  ```

  (The path is the folder that contains `bin/`. Reopen the shell after `setx`. A path or version
  that does not exist is an error, never a silent fallback to another install.)

- **SEGGER J-Link software pack** - install it (https://www.segger.com/downloads/jlink/) so the
  probe drivers and the J-Link DLL are present. The `jlink` MCP server drives flashing and runtime
  debug through these. Set the VS Code setting `jlinkMcp.jlink.installDir` to its folder (section 5a).

- **MCUXpresso for VS Code extension** - provides the SDK import (section 6), the interactive debug
  launch, a convenient toolchain bundle, and the `mcuxpresso-tools` MCP server (section 5c). Install it with
  the MCUXpresso Installer, or separately from the NXP Semiconductors publisher page:
  https://marketplace.visualstudio.com/publishers/NXPSemiconductors

---

## 5. Install the MCP servers

Board Migrator uses three MCP servers: `jlink`, `chipdocs` and `mcuxpresso-tools`. Make all three available to your agent. GitHub Copilot finds the `jlink` server of its extension by itself; when your agent does not find a server, it offers to add the entry for you (section 2d), or you add it yourself with the sample of section 5d.

### 5a. jlink MCP server

Install it from the VS Code extensions marketplace:
https://marketplace.visualstudio.com/items?itemName=Klievan.jlink-mcp

From a terminal: `code --install-extension Klievan.jlink-mcp`. It depends on Node.js (section 2).

Tell the server where J-Link is. It finds a J-Link folder without a version in its name
(`C:\Program Files\SEGGER\JLink`) by itself, but the MCUXpresso Installer installs
`C:\Program Files\SEGGER\JLink_V<version>`, so the server does not find it. Set the VS Code user
setting `jlinkMcp.jlink.installDir` (Settings, search for `jlinkMcp`, or `settings.json`) to the
newest of those folders, then reload the VS Code window. J-Link does not have to be on `PATH` for
this:

```json
"jlinkMcp.jlink.installDir": "C:\\Program Files\\SEGGER\\JLink_V<version>"
```

The agent can set it for you after your yes (section 2d). For a server entry of your own, the
environment variable `JLINK_INSTALL_DIR` does the same.

The source is at https://github.com/klievan/jlink-mcp if you prefer to clone it and run
`npm install` yourself.

**NOTE:** when you add the entry yourself, the sample MCP settings of section 5d point into the
extension folder; you only have to change the user ID. If you have auto-update enabled, you might have to
update the path periodically, as the extension directory name changes after every update (it includes
the version number). An entry the agent added for you has the real path of the installed version.

### 5b. chipdocs MCP server

The read-only NXP board/MCU/peripheral reference lookup. Follow the NXP instructions:
https://community.nxp.com/t5/Agentic-AI-Development/Getting-Started-MCP-Server-for-Documentation/ta-p/2415278

**You will need to re-authenticate the chipdocs server daily, or every time you open VS Code.**
If chipdocs shows an error in the list of enabled MCP servers, it has asked you to authenticate.

If chipdocs is unreachable during a run, the agent tells you that it could not confirm a hardware
fact through chipdocs and continues with your documentation and the SDK.

### 5c. mcuxpresso-tools MCP server

It is provided by the NXP MCUXpresso for VS Code extension. Install the extension with the MCUXpresso
Installer, or separately from the NXP Semiconductors publisher page of the Visual Studio Marketplace:
https://marketplace.visualstudio.com/publishers/NXPSemiconductors

The agent uses it to find toolchains, registered SDKs and debug probes (Phase 0), to register or install the
EVK SDK and a missing Arm GNU toolchain or SEGGER install (only after you agree), to create the project
scaffold (Phase 5), to flash, and to read the linker script and image information. The build itself is a
plain `cmake` run, not this server.

If the server is not available, the run continues: the agent warns you, and Phase 5 may have to author the
build files by hand. If it is not listed in your harness, check that the extension is installed and enabled.

### 5d. Sample MCP settings (when your agent does not find the servers)

The agent can add these entries for you after your yes (section 2d). To add them yourself, put them in
your MCP configuration file and adjust the paths to your installation (the jlink version folder in
particular).

- GitHub Copilot in VS Code: your user `mcp.json` (the command "MCP: Open User Configuration" opens it),
  under `servers`.
- Claude Code: `.mcp.json` in your project, under `mcpServers`.

```json
"chipdocs": {
  "url": "https://mcp.gw.ext.nxp.com/mcp",
  "type": "http"
},
"jlink": {
  "type": "stdio",
  "command": "node",
  "args": [
    "C:\\Users\\<user_id>\\.vscode\\extensions\\klievan.jlink-mcp-0.8.0\\out\\mcp\\standalone.js"
  ]
}
```

---

## 6. Get the EVK SDK and Import To VSCode

Board Migrator builds the ported project INSIDE an EVK SDK that you provide - it is the only SDK
used for references, drivers, startup, linker scripts, and the deliverable. You must download it
yourself; the skill does not fetch it.

Download the STANDALONE SDK for the EVK that corresponds to the MCU you want to target (not a
generic bundle) from the MCUXpresso SDK Builder:

https://mcuxpresso.nxp.com/select

Steps:

1. Select your EVK/board - or the MCU it is built around - on the SDK Builder page.
2. Build and download the standalone SDK archive.
3. Unzip it to a local folder.
4. Go to the MCUXpresso VSCode extension and select```Import Repository -> Local -> <download_Location>```

That unzipped folder is also the path you pass as `inputs.evk_sdk` in the migration config.

---

## 7. Install the skills

Copy the seven skill folders into a skills folder that your harness reads. In the release zip they
are in the `skills` folder. The skill folders must sit DIRECTLY inside the harness
skills folder (for example `~/.copilot/skills/board-migrator/SKILL.md`), not inside an extra
`aefms/` or `skills/` folder.

The skills are discovered from any of these locations (the first match wins when a skill looks up
its own scripts):

| Harness | Global (all projects) | Per project |
| --- | --- | --- |
| GitHub Copilot (VS Code) | `~/.copilot/skills/`, `~/.claude/skills/`, `~/.agents/skills/` | `.github/skills/`, `.claude/skills/`, `.agents/skills/` |
| Claude | `~/.claude/skills/` | `.claude/skills/` |

The locations depend on your harness; for Copilot see
https://code.visualstudio.com/docs/agent-customization/agent-skills#_skill-locations

Example for a global GitHub Copilot install (PowerShell, from the top folder of the unzipped
package):

```powershell
$dest = "$HOME\.copilot\skills"
New-Item -ItemType Directory -Force $dest | Out-Null
foreach ($s in 'board-migrator','board-migrator-installer','cortex-m-debug','layer-labeler','mcu-feasibility-assessor','mcu-runtime-debug','pin-clock-config') {
  Copy-Item -Recurse -Force ".\skills\$s" $dest
}
```

For Claude Code, use `$HOME\.claude\skills` as `$dest`. Restart VS Code afterwards and reopen your
migration folder, so the harness reads the new skills.

After copying, the skills folder should look like this:

```
board-migrator/
  SKILL.md
  references/
  scripts/
board-migrator-installer/
  SKILL.md
  references/
  scripts/
cortex-m-debug/
layer-labeler/
mcu-feasibility-assessor/
mcu-runtime-debug/
pin-clock-config/
```

The skills do not need anything else from the package: `README.md` and the `docs` folder are for
you, not for the agent.
