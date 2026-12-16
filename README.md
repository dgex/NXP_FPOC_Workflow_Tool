# Automated Embedded Firmware Migration System
An artifact-driven AI tool for porting embedded firmware projects onto NXP boards.

# Quick install

1. **Open VS Code in the folder of your migration project** (the workspace). The typical folder structure is shown in "Quick summary" below.
2. **Tell the agent where the zip file is** and ask it to install the skills of the package into your USER skills folder: `~/.copilot/skills` for GitHub Copilot, `~/.claude/skills` for Claude Code. For example: "Install the skills of the package `<path>\board-migrator-1.0.0.zip` into my user skills folder." The agent unpacks the zip and copies the seven skill folders (the `skills` folder of the package) directly into that folder.
3. **Restart VS Code and reopen the same folder**, so the agent reads the new skills.
4. **Run `/board-migrator-installer`** in the agent chat. It is a slash command and works in GitHub Copilot and in Claude Code. The agent checks what is missing on your machine and installs the necessary software. It asks before every install, you can say no and install a tool yourself, and it needs no migration project folder. If it asks you to reload VS Code (after it installed an extension or set a setting), do it and run the command again until nothing is missing.
5. **Run `/board-migrator`** to start a migration. The agent shows the launch notice and runs the same check again; if something is still missing it tells you to run `/board-migrator-installer`.

To install by hand instead, see [docs/installation_guide.md](docs/installation_guide.md). It covers the build tools, the NXP tooling, the MCP servers, the EVK SDK and the skills folders.

The package holds `README.md` (this file), `LICENSE.txt`, `SBOM-board-migrator.spdx.json`, the `docs` folder and the `skills` folder. The skills need nothing from the package except their own folders.

# Quick summary
1. Install: follow the **Quick install** above. The remaining tools (Git, Python, ARM GCC, CMake, Ninja, the NXP tooling and the MCP servers) are installed by the agent when you run `/board-migrator-installer`, or by you with the installation guide.
2. Minimum recommended model: **Sonnet 5.5 with high thinking**.
3. Download the application you need to port and all the relevant documentation for the boards/MCUs/hardware you are using. The typical folder structure is:
    ```
    app_port/
      migration_config.json
      app_source/
      SDK/
      source_board_docs/
        netlist, BOM (or schematic PDF)
        RM
        datasheet
        etc.
        additional_hardware_docs/
          netlist, BOM (or schematic PDF), reference manuals, etc.
      target_board_docs/
        netlist, BOM (or schematic PDF)
        RM
        datasheet
        etc.
        additional_hardware_docs/
          netlist, BOM (or schematic PDF), reference manuals, etc.
    ```
    `additional_hardware_docs/` is for the hardware that the board's own schematic, BOM and netlist do not cover: shields and connected modules such as an LCD. Put its netlist and BOM (or schematic PDF), reference manuals and datasheets there, inside the folder of the board it attaches to (source or target).

    About the schematic files: put a **netlist and a BOM** in each folder when you can. The agent parses them, and they are the most reliable source for what is populated and how the nets connect. A **schematic PDF (text, not scanned)** is the fallback: the agent reads its text, and every fact taken only from it is marked unverified for you to confirm. Native CAD schematic files (KiCad `.kicad_sch`, Altium `.SchDoc`, OrCAD `.dsn`) and schematic images cannot be read yet, so export the netlist (KiCad `.net`, an Altium or OrCAD Telesis or Protel netlist, or IPC-D-356) and the BOM (CSV or XLSX) from your CAD tool.
4. Create the **migration_config.json**, or skip this step: if the agent finds no `migration_config.json` in the folder you give it (or in the project location), it drafts one from what it finds (your folders, PATH and the MCUXpresso extension), shows you every value and where it came from, asks you to confirm it and fill the gaps, and writes it in that folder. It never overwrites an existing file. To write it yourself, see ```skills/board-migrator/references/migration_config.example.json```, ```skills/board-migrator/references/migration_config.schema.json```, and the example in section 1 of this readme.
5. The SDK: once the config is confirmed the agent checks that your SDK is registered with the MCUXpresso VSCode extension and registers it for you (a local folder or archive); if it is not on disk it offers to download it, and a missing Arm GNU toolchain or SEGGER install is offered too. Nothing is installed without your yes. You can still import the SDK yourself first (installation guide, section 6).
6. Tell the agent to port the application in ```<path_to_port_directory>``` (or in ```<path_to_port_directory>/migration_config.json``` when you wrote one)

# Board Migrator - Getting Started

Board Migrator is an artifact-driven NXP embedded-migration skill. It ports a project from any
vendor board (ST, Microchip, Renesas, TI, hobby projects) - or a natural-language idea - onto an
NXP board by creating a NEW, standalone, compilable project from scratch inside a user-provided
EVK SDK, built with ARM GCC and compatible with NXP's VSCode MCUXpresso extension.

It ships with five bundled sub-skills that the orchestrator invokes automatically:

- `mcu-feasibility-assessor` - fit check (flash/RAM/pins/peripherals) before any porting. It
  verifies the target part/board and its SoC facts through the `chipdocs` MCP server.
- `layer-labeler` - classifies every source file into an architectural layer.
- `pin-clock-config` - generates `pin_mux.c/.h` + `clock_config.c/.h` via a locally installed
  NXP Config Tools. The tool creates the starting configuration and supplies the pin data itself
  (the first run for an MCU may download its data); bundled files are an offline fallback.
- `mcu-runtime-debug` - flashes the board and triages runtime faults via the jlink MCP server.
- `cortex-m-debug` - How to debug faults on Cortex-M processors.

This guide is Windows-first.

Paths such as `board-migrator/scripts/bm.py` start at the folder that holds the skill folders: `skills/` in the package and in the clone, or your user skills folder (for example `~/.copilot/skills/`) after the install. Commands that run a script from the package are written with `skills\`; after the install use the path of your skills folder instead.

---

## 1. Run a migration

### Configure via JSON (recommended)

Instead of typing all the inputs into the prompt, front-load an entire run with a single JSON
config file. The skill is JSON-first with interactive fallback: when a config is present it is the
source of truth, and the agent only prompts for REQUIRED fields that are missing or invalid.

Start from the bundled template and schema:

- `board-migrator/references/migration_config.example.json` - a ready-to-copy starting point.
- `board-migrator/references/migration_config.schema.json` - the full field reference (draft-07
  JSON Schema).

Copy the example to your own file (e.g. `migration_config.json`) and edit it. The config has these
top-level objects:

```json
{
  "project": {
    "demo_name": "mcxn947_videostreaming_port",
    "target_is_evk": true
  },
  "inputs": {
    "source_project": "C:/Users/<user>/workspace/stm32_videostreaming_port/STM32-USB-VideoStreaming",
    "source_docs": "C:/Users/<user>/workspace/stm32_videostreaming_port/source_bord",
    "target_docs": "C:/Users/<user>/workspace/stm32_videostreaming_port/target_board",
    "evk_sdk": "C:/Users/<user>/workspace/stm32_videostreaming_port/SDK_26_06_00_FRDM-MCXN947"
  },
  "tools": {
    "arm_gcc_bin": "C:/Users/<user>/.mcuxpressotools/arm-gnu-toolchain-14.2.rel1-mingw-w64-x86_64-arm-none-eabi/bin",
    "cmake": "C:/Users/<user>/.mcuxpressotools/cmake-3.30.0-windows-x86_64/bin/cmake.exe",
    "ninja": "C:/Users/<user>/.mcuxpressotools/ninja-1.13.2/ninja.exe",
    "python": "C:/Users/<user>/AppData/Local/Python/bin/python.exe",
    "config_tools_path": "C:/NXP/MCUX_CFG_26.06",
    "jlink": "C:/Program Files/SEGGER/JLink_V952"
  },
  "memory": {
    "enabled": true,
    "repo_url": "ssh://git@git.example.com/<org>/aefms-knowledge-base.git",
    "repo_path": "C:/Users/<user>/workspace/aefms-knowledge-base",
    "cache_dir": "C:/Users/<user>/.boardmig/memory/aefms-knowledge-base",
    "publish": "branch",
    "scrub_terms": ["StreamCam", "Acme Robotics"]
  },
  "env": {
    "MCUX_CONFIG_TOOLS_PATH": "C:/NXP/MCUX_CFG_26.06",
    "ARMGCC_DIR": "C:/Users/<user>/.mcuxpressotools/arm-gnu-toolchain-14.2.rel1-mingw-w64-x86_64-arm-none-eabi"
  },
  "additional_hardware": [
    {
      "name": "NXP 3.5 inch 480x320 IPS TFT LCD Module",
      "type": "breakout",
      "interface": "FlexIO on the J8 header",
      "connection": "J8 header",
      "part_number": "LCD-PAR-S035",
      "docs": "C:/Users/<user>/workspace/stm32_videostreaming_port/lcd_par_s035"
    }
  ]
}

```

What each object is for:

- `project` - optional identity. `demo_name` names the new project folder, which is created at
  `./output/<demo_name>/` (derived from the source if omitted); `target_is_evk` is `true` for the
  EVK board itself or `false` for a distinct custom board (auto-detected if omitted).
- `inputs` - the migration paths. Only `source_project` and `evk_sdk` are REQUIRED. Everything
  else (`source_config`, `target_board_config`, `source_docs`, `target_docs`, `evk_design`) is
  OPTIONAL - many projects have no vendor config artifact, and absence is NOT an error (the agent
  falls back to init code, then documentation).
- `tools` - OPTIONAL explicit paths to build/debug tools so the agent does not search PATH: `arm_gcc_bin`,
  `cmake`, `ninja`, `make` (instead of ninja), `python`, `config_tools_path` and `jlink`. Each
  field may be a bin directory or a direct executable. Absent fields fall back to PATH discovery.
- `env` - OPTIONAL session environment variables applied only if not already set (e.g.
  `MCUX_CONFIG_TOOLS_PATH`, `ARMGCC_DIR`).
- `additional_hardware` - OPTIONAL list of extra attached parts (shields, click boards, breakouts,
  displays, external memory or radios) that the source project and board docs would not reveal.
  Only `name` is required for each entry. The `docs` of an entry can point to its folder under
  `additional_hardware_docs/` of the board it attaches to (see the folder structure in the quick summary).
- `memory` - OPTIONAL settings for shared lesson memory (see below). Every key is optional and
  memory works with none of them set:
  - `enabled` - `true` turns memory on. Default `false` (memory is off); see "Turning memory on" below.
  - `repo_url` - the knowledge repository to clone. Needed when `enabled` is true, unless `repo_path`
    is set. There is no default: with neither, memory stays off and the run goes on.
  - `repo_path` - use an existing local clone as-is instead of cloning (reviewers, offline work).
    Falls back to the `BOARDMIG_MEMORY_REPO` environment variable. If the folder does not exist,
    the skill warns and uses `repo_url` instead.
  - `cache_dir` - where the skill keeps its own clone. Default `~/.boardmig/memory/<hash of
    repo_url>`. Do not edit that clone by hand; each run resets it.
  - `pr_link_template` - the pull-request URL for the run branch, for a server that prints no link when
    the branch is pushed. Placeholders `{host}`, `{owner}`, `{repo}`, `{branch}` and `{branch_urlencoded}`
    are filled from `repo_url`, for example `https://{host}/{owner}/{repo}/compare/{branch}`. Not needed
    for github.com and gitlab.com. Without a link the skill prints the branch name instead.
  - `publish` - `branch` (default) pushes this run's lesson branch at the end and prints the
    pull-request link; `off` keeps the lessons local.
  - `scrub_terms` - extra words (customer, product or board names) that must be removed from
    lessons. The source folder name and demo name are always removed.

- `index` - OPTIONAL settings for the page index of your documents (see "Your documents are
  indexed" below). One key: `cache_dir`, a folder where an indexed document is stored by its file
  hash so the next run on the same machine does not read it again. There is no shared cache
  unless you set it.

- `guidelines` - OPTIONAL coding guidelines of your own. The skill ships a default embedded C
  guideline (`board-migrator/references/guidelines/embedded_c_guidelines.md`) that is always used.
  `files` is a list of extra guideline files (plain text or Markdown, UTF-8), for example your
  team's coding standard: `"guidelines": { "files": ["C:/work/team_c_rules.md"] }`. They are added
  after the default, and where they conflict the LATER file wins, so your file wins over the
  default. At the plan gate the skill lists the guideline files and the assumptions it will make;
  your approval is bound to their content, so a changed guideline file asks for a new approval.
  The guidelines are followed, not certified: no compliance claim is made. Any deviation is
  recorded in `output/deviations.md` and you approve it at the milestone sign-off.

- `debug` - OPTIONAL limits of the debug budget in Phase 7: `max_minutes` (default 15) and
  `max_iterations` (default 5, failed flash/reset/triage/rebuild rounds). Each milestone has its own budget,
  and the clock starts at the first flash of the milestone, so the time spent on the build is not counted.

A partial file is valid - keep only the keys you need and drop or blank the rest.

The preflight check can consume the same config so it finds an explicitly configured toolchain
without PATH discovery:

```powershell
python skills\board-migrator\scripts\bm.py env --config C:\work\migration_config.json
```

Then ask your agent to run the skill against the config, for example:

> Run board-migrator using `C:\work\migration_config.json`.

### Or just describe it in the prompt

If you prefer, skip the file and describe the inputs in natural language - the agent maps them to
the same fields and prompts for any REQUIRED one it is missing:

> Migrate my STM32 blinky project at `C:\work\stm32-blink` (maps to `inputs.source_project`) onto
> the FRDM-MCXN947 using the EVK SDK at `C:\nxp\mcuxsdk` (`inputs.evk_sdk`). Docs are in
> `C:\work\stm32-blink\docs` (`inputs.source_docs`) and `C:\nxp\mcxn947-docs` (`inputs.target_docs`).

Either way, the skill runs its preflight check, feasibility assessment, layer labeling, pin/clock
generation, project authoring, build, and (optionally) flash + runtime debug.

### Your documents are indexed, not read in full

In Phase 1 the skill indexes the folders you gave as `source_docs`, `target_docs`, `evk_design` and the
`docs` of each `additional_hardware` item (`board-migrator/scripts/inputs_index.py`, run as
`bm.py inputs build ...`). A reference manual of 3000 pages is split into pages and stored in a
local SQLite file under `./output/inputs_index/`, so the agent can open the outline, search for a
word and read only the pages a fact needs. Every fact taken from a document carries its document and
page, and the end of Phase 1 is blocked when a cited document or page does not exist. The text stays
on your machine and is never sent to the memory repository.

- Formats: text PDF, HTML, Markdown and plain text. PDF needs `pip install pypdf`.
- A scanned PDF (no text layer) is reported as "needs OCR"; no OCR is done. Facts from it are marked
  not verified. Give the skill a text export, a BOM or a netlist instead.
- BOM and netlist files are not page-indexed; they are parsed by `bm.py inputs tables build`
  (`board-migrator/scripts/inputs_tables.py`): KiCad, Telesis, Protel and IPC-D-356 netlists, and CSV or
  XLSX BOMs. They are the most reliable source for what is populated and how nets connect, so export
  both from your CAD tool when you can. Look things up with `bm.py inputs tables net|pin|part|search`.
- Every fact in the Phase 1 analysis files says how reliable its source is (`reliability`: netlist, bom,
  structured, chip_docs, document, declared, pdf_unreliable, unindexed) and cites its source: a page,
  a net or a reference designator.
- When only a schematic PDF exists, the skill tells you so ("No BOM or netlist found. Export both from
  your CAD tool for reliable results. Continuing with the PDF, marked unreliable.") and lists every
  fact that rests only on it in `analysis/unverified_facts.md`. You confirm that list at the plan gate
  (`bm.py inputs unverified` prints it); the approval is bound to it.
- Optional config keys `inputs.source_netlist`, `inputs.source_bom`, `inputs.target_netlist` and
  `inputs.target_bom` name these files; without them the draft looks in your documentation folder.
- The EVK SDK is indexed too, but only its structure (`bm.py inputs sdk build`,
  `board-migrator/scripts/inputs_sdk.py`): the paths of boards, devices with their linker and startup
  files, drivers and examples. No SDK file text is stored and the SDK is never changed. It takes a few
  seconds and saves the agent from listing the SDK tree again and again. Look things up with
  `bm.py inputs sdk board|device|driver|example|search`, for example
  `bm.py inputs sdk example --board frdmmcxn947 --find "lpuart polling"`. If the SDK version changes,
  the skill warns you and the index is built again.
- A large manual takes about a minute to index. If a time limit ends the run, run the same command
  again; it continues where it stopped.
- Search from the command line: `python skills\board-migrator\scripts\bm.py inputs search "LPUART clock"
  --out .\output`.

### Where the output goes

Everything is written under `./output/` (relative to where the agent runs): the new project at
`./output/<demo_name>/`, and the migration artifacts (plan, manifest, layer map, feasibility
report, migration log, README) directly in `./output/`. One `./output/` holds one migration.

The migrated project keeps the structure of your source project: the same folders, file names and
application-level names, changed only where the new board forces it. The plan lists what happens to
every source file (kept, moved, replaced or dropped, with a reason) in `./output/structure_map.md`,
with a before and after folder tree and a retention summary, and you confirm it at the plan gate.

### Shared lesson memory

Memory is OFF by default. When it is on, the skill refreshes a local copy of your team's knowledge
repository at the start of a run (it needs your SSH access to that Git server), and as it works it
records abstracted lessons on a new branch. At the end it pushes that branch and prints a
pull-request link for a person to review. It never pushes the default branch, and a failure
never blocks the migration.

#### Turning memory on

Add this to your `migration_config.json`:

```json
"memory": { "enabled": true, "repo_url": "ssh://git@git.example.com/<org>/aefms-knowledge-base.git" }
```

Set `repo_url` to your team's knowledge repository; the skill clones it for you. There is no default
repository: with `enabled` true and neither `repo_url` nor `repo_path`, memory stays off and the run
goes on. The other keys are optional: `repo_path` (an existing local clone, used as it is),
`cache_dir` (where the skill keeps its own clone), `publish` (`branch` or `off`) and `scrub_terms`
(extra words to remove from lessons). You need SSH access to the knowledge repository. To force
memory off for one session whatever the config says, set the environment variable
`BOARDMIG_MEMORY=off`.

---

## 2. Troubleshooting

- **`bm.py env` reports FAIL / `ENV_CHECK_RESULT=fail`** - install the listed tool(s) (see the
  installer links in section 2a of `docs/installation_guide.md`, or the matching `choco install -y ...` line), reopen the shell, and
  re-run.
- **`choco` not found** - reopen the shell after installing Chocolatey; confirm with
  `choco --version`.
- **`node` / `npm` not found** - reopen the shell after installing Node.js (installer or
  `choco install -y nodejs-lts`); confirm with `node --version`.
- **Pin/clock generation fails / Config Tools not found** - install NXP Config Tools (the error
  lists the installed versions) or set `MCUX_CONFIG_TOOLS_PATH` (section 4 of `docs/installation_guide.md`), then reopen the shell.
  `PIN_NOT_FOUND` / `IP_NOT_ON_PIN` errors mean the pin name or IP is not valid on that device;
  the message gives the device's own spelling or the peripherals the pin can carry.
- **EVK SDK not found / no reference examples** - download the STANDALONE SDK for your EVK's MCU
  from https://mcuxpresso.nxp.com/select, unzip it, and pass that folder as `inputs.evk_sdk`
  (section 6 of `docs/installation_guide.md`).
- **jlink MCP not connecting** - confirm the SEGGER J-Link software is installed, the probe is
  plugged in, and the `jlink` MCP server is registered and running (section 5 of `docs/installation_guide.md`). If you use the
  extension, check that the version folder in your MCP settings still matches the installed
  extension.
- **mcuxpresso-tools MCP not available** - install the MCUXpresso for VS Code extension (section 5c of `docs/installation_guide.md`) and make
  sure it is enabled. The run continues without it, but SDK registration is manual and Phase 5 may have to
  author the build files by hand.
- **chipdocs shows an error / agent says it is not using chipdocs** - re-authenticate the
  server (section 5b of `docs/installation_guide.md`); this is needed daily or every time you open VS Code. The agent continues
  without it, but facts it could not confirm are marked as such.
- **Agent cannot find a skill's scripts** - the skill folders must sit directly inside a skills
  folder from the table in section 7 of `docs/installation_guide.md`, not inside an extra `aefms/` folder.
- **COM port busy / serial log empty** - a previous serial reader may still hold the port; close
  other terminals/debuggers, unplug/replug the probe, and confirm `pyserial` is installed.
- **`arm-none-eabi-gcc` not found / build cannot find the compiler** - add the toolchain `bin` to
  PATH and set `ARMGCC_DIR` to the toolchain ROOT (section 3 of `docs/installation_guide.md`), then reopen the shell. Reusing the
  MCUXpresso Tools toolchain? It lives under
  `C:\Users\<your_id>\.mcuxpressotools\arm-gnu-toolchain-...\`.
- **PATH changes not taking effect** - installers, Chocolatey and `setx` update the environment for
  NEW shells; always open a fresh shell after installing.

---
