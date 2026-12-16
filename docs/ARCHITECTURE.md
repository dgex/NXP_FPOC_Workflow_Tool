# Board Migrator - Architecture Document

**Version:** 1.0.0
**Applies to:** board-migrator 1.0.0 and its bundled sub-skills
**Status:** Baseline architecture reference

---

## Table of Contents

1. [Introduction](#1-introduction)
2. [System Overview](#2-system-overview)
3. [Design Principles](#3-design-principles)
4. [Component Architecture](#4-component-architecture)
5. [Orchestration Pipeline (Phases 0-9)](#5-orchestration-pipeline-phases-0-9)
6. [Sub-Skill Deep Dives](#6-sub-skill-deep-dives)
7. [External Interfaces and Dependencies](#7-external-interfaces-and-dependencies)
8. [Data Contracts and Artifacts](#8-data-contracts-and-artifacts)
9. [Control Flow and Hard Gates](#9-control-flow-and-hard-gates)
10. [Directory and Artifact Layout](#10-directory-and-artifact-layout)
11. [Cross-Cutting Concerns](#11-cross-cutting-concerns)

---

## 1. Introduction

### 1.1 Purpose

This document describes the architecture of **Board Migrator**, an artifact-driven
NXP embedded-migration system, and its five bundled sub-skills. It
defines the components, their responsibilities, how they interact, the
data contracts that flow between them, and the control-flow gates that govern the
migration pipeline.

### 1.2 What Board Migrator Is

Board Migrator ports a project from any vendor board (ST, Microchip, Renesas, TI,
hobby projects) - or from a natural-language idea - onto an NXP board by creating a
**NEW, standalone, compilable project from scratch** inside a user-provided EVK SDK.
The deliverable is a freestanding project built with ARM GCC and compatible with
NXP's VSCode MCUXpresso extension.

The system is implemented as a set of **Agent Skills** (SKILL.md files following the
agentskills.io specification). Each skill is a package of instructions, reference
documents, and helper scripts that an AI agent loads and executes. The orchestrator
skill (`board-migrator`) drives the end-to-end workflow and delegates well-defined
phases to specialized sub-skills.

### 1.3 Skill Inventory

| Skill | Version | Role |
|-------|---------|------|
| `board-migrator` | 1.0.0 | Orchestrator - drives Phases 0-9 and delegation |
| `board-migrator-installer` | 1.0.0 | Stand-alone: installs the software the run needs (run `/board-migrator-installer` before the first migration; needs no workspace folder) |
| `mcu-feasibility-assessor` | 1.0.0 | Phase 2 - resource fit check and verdict; verifies the target part/board via `chipdocs` |
| `layer-labeler` | 1.0.0 | Phase 3 - classify every source file by architectural layer |
| `pin-clock-config` | 1.0.0 | Phase 6 - generate pin_mux + clock_config via local NXP Config Tools |
| `mcu-runtime-debug` | 1.0.0 | Phase 7 - flash and runtime-verify via the jlink MCP server |
| `cortex-m-debug` | 1.0.0 | Phase 7 fault decode/classification (reached through mcu-runtime-debug) |

### 1.4 Definitions

- **EVK SDK** - the user-provided, read-only MCUXpresso SDK for the target board's MCU.
  It is the single source of drivers, startup code, linker scripts, and build conventions.
- **Artifact** - a machine- or human-readable file produced during a migration
  (plan, manifest, layer map, feasibility report, logs). Artifacts are the hand-off
  contract between the orchestrator and its sub-skills.
- **Layer** - an architectural classification of a source file (see the layer taxonomy
  in Section 6.2).
- **Milestone** - one incremental bring-up step in Phase 7 (boot, clocks, memory,
  peripherals, application).
- **MCP server** - a Model Context Protocol server providing structured tools to the agent
  (`chipdocs`, `mcuxpresso-tools`, `jlink`).

---

## 2. System Overview

### 2.1 High-Level Model

Board Migrator treats a migration as a **bottom-up board bring-up**: it never guesses
hardware facts; it derives them from user-provided artifacts, the read-only NXP
`chipdocs` MCP server, and the provided EVK SDK. The output is a brand-new project,
not a mutation of the source or of the SDK example.

```mermaid
flowchart TB
    subgraph Inputs
        SRC["Source project<br/>(vendor board or NL idea)"]
        SDOCS["SOURCE_DOCS / TARGET_DOCS<br/>(schematics, RMs, BOMs)"]
        SDK["EVK SDK (read-only)"]
        CFG["migration_config.json<br/>(optional front-load)"]
    end

    subgraph Orchestrator["board-migrator (orchestrator)"]
        P0["Phase 0-1<br/>Preflight + Ingest"]
        P2["Phase 2 gate"]
        P3["Phase 3-4 gate"]
        P5["Phase 5<br/>Scaffold"]
        P6["Phase 6"]
        P7["Phase 7 loop"]
        P8["Phase 7.5-8"]
    end

    subgraph SubSkills["Delegated sub-skills"]
        FEAS["mcu-feasibility-assessor"]
        LAYER["layer-labeler"]
        PIN["pin-clock-config"]
        JLINK["mcu-runtime-debug"]
        CM["cortex-m-debug"]
    end

    subgraph MCP["MCP servers"]
        CD["chipdocs"]
        MX["mcuxpresso-tools"]
        JL["jlink"]
    end

    Inputs --> Orchestrator
    P2 -.delegates.-> FEAS
    P3 -.delegates.-> LAYER
    P6 -.delegates.-> PIN
    P7 -.delegates.-> JLINK
    JLINK -.consults.-> CM
    Orchestrator --> CD
    Orchestrator --> MX
    JLINK --> JL
    P8 --> OUT["./output/DEMO_NAME/<br/>+ migration artifacts"]
```

### 2.2 Deliverable Location

All deliverables live under `./output/`:

- The new freestanding **project** at `./output/${DEMO_NAME}/`.
- The migration **artifacts** directly in `./output/`: `migration_plan.md`,
  `migration_manifest.json`, `layer_map.*`, `feasibility.md`, `migration_log.md`,
  `fidelity_report.md`, `README.md`, `analysis/`, `debug/`.

One `./output/` holds exactly one migration. The EVK SDK tree is left untouched; the
new project references it out-of-tree via an absolute `SdkRootDirPath`.

---

## 3. Design Principles

The orchestrator is built on six load-bearing ideas that constrain every component:

1. **The provided EVK SDK is the one source of drivers/build conventions (READ-ONLY).**
   The agent reads from the SDK but never writes into it. All deliverables go under
   `./output/`.

2. **The SDK example is a REFERENCE, not the shipped program.** The agent studies the
   SDK's `hello_world` (and related examples) to learn correct project STRUCTURE
   (CMake / Kconfig / example.yml wiring, startup, linker, flash config, `fsl_*` usage)
   but does NOT inherit demo behavior, magic numbers, baud rates, or comments.

3. **Create a NEW standalone FREESTANDING project** at `./output/${DEMO_NAME}/`,
   preferably scaffolded via the MCUXpresso MCP server so build wiring is correct by
   construction. Hand-authoring build files is the fallback.

4. **Hardware facts come from artifacts, docs read in full, and `chipdocs`.** Source
   authority order: vendor config file (`.ioc`/dts/`sdkconfig`/`.mex`/`pins_arduino.h`)
   -> init/pin-config code -> `SOURCE_DOCS` folder -> linker/`.map`. Target facts are
   modeled in three separate layers: SoC legality (constraint), EVK proven template,
   and new/custom board authority. Every NXP fact is verified against `chipdocs`.

5. **Preserve the APPLICATION layer; replace only hardware-dependent layers.** Every
   file is labeled by layer (Phase 3) before any edit; migration edits are confined to
   HAL/driver, BSP/board, port-glue, and build/config.

6. **Bring the system up bottom-up.** Order of hardware necessity: boot/startup ->
   clocks/PLLs -> memory (MPU/cache, regions, linker/heap/stack) -> core peripherals
   (power, pin mux, GPIO, buses) -> higher-level peripherals (DMA, timers, comms) ->
   application. Phase 7 is a milestone-by-milestone loop that verifies each tier before
   climbing.

### 3.1 Interaction Model: Bounded Clarification

The agent asks the user (one question at a time, with concrete options) ONLY when an
ambiguity is MATERIAL to correctness (e.g. a source peripheral maps to more than one
viable NXP IP, a capability gap needs a decision, an application-boundary tradeoff, an
ambiguous layer classification that changes whether a file is edited). For cosmetic or
trivial matters it applies a documented DEFAULT and announces it. It never silently
guesses a material decision and never fabricates a hardware fact.

## 4. Component Architecture

### 4.1 Component Responsibility Matrix

| Component | Phase | Owns | Consumes | Produces |
|-----------|-------|------|----------|----------|
| `board-migrator` (orchestrator) | 0,1,4,5,7,8 | End-to-end workflow, plan gate, scaffolding, build loop, README | `migration_config.json`, source project, docs, EVK SDK, `chipdocs` | `migration_plan.md`, `migration_manifest.json`, project, `migration_log.md`, `README.md` |
| `mcu-feasibility-assessor` | 2 | REQUIRED-vs-AVAILABLE envelope | source `.map`/linker sizes, EVK linker/board files, `chipdocs`, target docs | `feasibility.md` + verdict |
| `layer-labeler` | 3 | Layer taxonomy + schema | source file tree, `scan_layers.py` output (the skill's own helper) | `layer_map.md`, `layer_map.json` |
| `pin-clock-config` | 6 | `pin_info` rules + local generate loop | `migration_manifest.json`, `pin_info.json`, NXP Config Tools | `pin_mux.c/.h`, `clock_config.c/.h` |
| `mcu-runtime-debug` | 7 (flash/verify) | Flash + runtime fault-triage loop | build `.elf`, `runners.yaml`, jlink MCP server | debug logs, fault -> lower-layer mapping |
| `cortex-m-debug` | 7 (fault decode) | Cortex-M fault decode/classification | captured fault registers from mcu-runtime-debug | root-cause classification |

### 4.2 Delegation Model

The orchestrator remains in control across the entire run. It activates a sub-skill
**at the seam** of the relevant phase, and the on-disk artifacts under `./output/`
are the hand-off contract. When a sub-skill returns, the orchestrator resumes at the
next phase. `cortex-m-debug` is a special case: it is NOT invoked directly by the
orchestrator - `mcu-runtime-debug` hands it the captured registers and maps the
decoded cause to a lower-layer file.

```mermaid
sequenceDiagram
    participant U as User
    participant BM as board-migrator
    participant FA as mcu-feasibility-assessor
    participant LL as layer-labeler
    participant PC as pin-clock-config
    participant JR as mcu-runtime-debug
    participant CM as cortex-m-debug

    U->>BM: run with migration_config.json
    BM->>BM: Phase 0-1 preflight + ingest
    BM->>FA: Phase 2 delegate
    FA-->>BM: feasibility.md + verdict
    alt INFEASIBLE
        BM->>U: warn (continue-degraded / mitigate / abort)
    end
    BM->>LL: Phase 3 delegate
    LL-->>BM: layer_map.md/.json
    BM->>U: Phase 4 PLAN GATE (layer map + plan) - STOP for approval
    U-->>BM: approve
    BM->>BM: Phase 5 scaffold project
    BM->>PC: Phase 6 delegate
    PC-->>BM: pin_mux + clock_config
    loop Phase 7 per milestone
        BM->>BM: integrate + raw cmake build
        BM->>JR: flash + runtime-verify
        JR->>CM: decode fault (if crash)
        CM-->>JR: root-cause class
        JR-->>BM: fault -> lower-layer file
        BM->>U: milestone sign-off - STOP
        U-->>BM: go / no-go
    end
    BM->>BM: Phase 7.5 fidelity reconciliation
    BM->>U: Phase 8 README
    BM->>U: Phase 9 lessons branch pushed + pull-request link
```

---

## 5. Orchestration Pipeline (Phases 0-9)

The complete step-by-step execution text lives in one file per phase,
`board-migrator/references/phases/phase_N.md` (index and journal hook table: `references/phases.md`);
the full rule text is in `references/critical_rules.md`; the error-handling table is in
`references/error_handling.md`. The pipeline below is the architectural summary.

| Phase | Name | Key actions | Gate/stop |
|-------|------|-------------|-----------|
| 0 | Preflight | Verify ARM GCC / CMake / Ninja / Python; confirm `SOURCE_PROJECT` + `EVK_SDK` exist; load optional `migration_config.json` via `load_config.py`; run `bm.py env`; detect `SOURCE_CONFIG`, `DEMO_NAME`, `TARGET_IS_EVK` | STOP if a toolchain or required input is missing |
| 1 | Ingest & parse | Read full doc set; query `chipdocs`; enumerate every source file; run `parse_source_config.py`; extract peripherals, config params, functional intent, FEATURE INVENTORY, pin->module map | - |
| 2 | Feasibility (gate) | Build REQUIRED-vs-AVAILABLE envelope; emit verdict | STOP + warn if INFEASIBLE (continue-degraded / mitigate / abort) |
| 3 | Layer labeling | Classify EVERY source file; emit `layer_map` | No standalone stop - approved at Phase 4 |
| 4 | Migration manifest (PLAN GATE) | Build board0->board1 IP/pin/clock/param map, capability gaps, port-glue plan and the `path_map` (what happens to every source file); emit `migration_manifest.json` + `migration_plan.md` + `structure_map.md`; present layer map AND plan (with the before/after tree and retention summary) together | **SINGLE PLAN GATE** - STOP for one explicit approval before any file is created/edited |
| 5 | Scaffold | Create new freestanding project at `./output/${DEMO_NAME}/` via `mcuxpresso_importExampleFromRepo` (`appType: Freestanding`) or `mcuxpresso_createProject`; hand-authoring is fallback | - |
| 6 | Pin/clock config | Derive `pin_info` -> `pin_info.json` -> run `gen_config.py`; drop 4 files into project; verify semantically | - |
| 7 | Integrate + build + flash/verify (LOOP) | `carry_in.py copy` first (whole-file byte copy of every `preserve` file); per milestone in bring-up order: integrate lower layers at full fidelity, raw `cmake --build` (MUST pass), flash + runtime-verify via `mcu-runtime-debug`, feature-fidelity check, present milestone | **Per-milestone sign-off** - ALWAYS stop (opt-out available); append to `migration_log.md` |
| 7.5 | Fidelity reconciliation (hard gate) | Reconcile delivered project vs approved `feature_inventory`; every in_scope feature at full scope, reductions gap-approved; delivered tree matches the approved `path_map` (`structure_check.py delivered`); write `fidelity_report.md` | STOP + finish/gap-approve anything missing before README |
| 8 | README | Write project README (source summary, board0->board1 map, net wiring, layer map summary, fidelity summary, test steps, AI notice) | - |
| 9 | Publish lessons | `memory.py publish`: validate, push the run branch of lessons (written during the run), print the pull-request link; skipped when memory is off | Never pushes the default branch; failure is soft |

### 5.1 Build Tooling Split

- **Scaffold / discovery / analysis / flash**: the `mcuxpresso-tools` MCP server
  (`listToolchains`, `listRepositories`, `listSupportedBoards/Examples`,
  `importExampleFromRepo`, `createProject`, `openImageInfo`, `openLinkerScript`,
  `programFlash`, `eraseFlash`).
- **BUILD (Phase 7)**: raw `cmake --build --preset` ONLY. `mcuxpresso_buildProject`
  does NOT surface compiler diagnostics to the agent, so the Phase 7 loop - which
  depends on reading and fixing errors - must use the raw `cmake` flow. Build env
  (`ARMGCC_DIR`, `SdkRootDirPath`, the MCUX venv on `PATH`) is read from the project's
  `mcux_include.json` and re-applied each bash block.
- **Flash**: the `jlink` MCP server is the primary flash + runtime-verify path;
  `mcuxpresso_programFlash` / `mcuxpresso_eraseFlash` are an additional non-J-Link option.

## 6. Sub-Skill Deep Dives

### 6.1 mcu-feasibility-assessor (Phase 2)

**Purpose:** Assess whether the embedded workload fits on the target NXP MCU/board
before any porting work. It builds a REQUIRED-vs-AVAILABLE resource envelope from
REAL artifacts and emits a verdict with a per-dimension table.

**Resource dimensions:**

| Dimension | REQUIRED source | AVAILABLE source |
|-----------|-----------------|------------------|
| Flash | source `.map` / linker sizes | EVK SDK linker script, `chipdocs` |
| RAM / SRAM (+ external memory) | source `.map` / linker | EVK linker script, SoC datasheet |
| Pins / GPIO | source pin map | board files, `chipdocs` |
| Peripheral instance counts | source config/init | SoC datasheet, `chipdocs` |
| Special features | source feature inventory | SoC part number, target docs |
| Voltage | source docs | target docs, datasheet |

**Verdicts:** `FEASIBLE` / `FEASIBLE-WITH-MITIGATIONS` / `INFEASIBLE`.

**Hard gate:** on a hard blocker it STOPS and warns the user with three choices -
continue (degraded), mitigate, or abort - before any real work begins.

**Output:** `feasibility.md` (per-dimension table + verdict).

### 6.2 layer-labeler (Phase 3)

**Purpose:** Classify EVERY source file in the project into exactly one architectural
layer. The layer map decides what is preserved vs replaced vs authored during migration.

**Layer taxonomy:**

| Layer | Meaning | Migration action |
|-------|---------|------------------|
| `APPLICATION` | Business/product logic, hardware-independent | PRESERVE (edits here trigger STOP + confirm) |
| `HAL/DRIVER` | Hardware abstraction / peripheral drivers | REPLACE with NXP SDK `fsl_*` equivalents |
| `BSP/BOARD` | Board support / bring-up, pin/clock init | REPLACE with target board config |
| `PORT-GLUE` | Adapter/shim between application and HAL | RE-AUTHOR against SDK APIs |
| `BUILD/CONFIG` | Build system, linker, project config | REPLACE with SDK conventions |
| `THIRD-PARTY` | Vendored external libraries | PRESERVE (unless hardware-coupled) |

**Hard gate:** the skill emits `layer_map.md` + a schema-conformant `layer_map.json`,
then STOPS as a HARD GATE for explicit user confirmation of every label/action before
any file is created or edited. (When invoked by the orchestrator, this confirmation is
folded into the single Phase 4 plan gate.)

**Draft helper:** `scan_layers.py` writes a rule based DRAFT (`layer_map.draft.json`) from file and
folder names, using `references/scan_rules.json` (a generic pack plus vendor packs, today ST). The
draft is not a map: its `generated_by` starts with `scan_layers.py` and `validate_artifact.py`
rejects it with `LAYER_MAP_UNREVIEWED` until a reviewer replaces it. `--compare DRAFT FINAL` writes
`layer_map_diff.md` with the changes the reviewer made.

**Outputs:** `layer_map.md` (human-readable), `layer_map.json` (schema-conformant).

### 6.3 pin-clock-config (Phase 6)

**Purpose:** Generate NXP pin-mux + clock configuration (`pin_mux.c/.h` +
`clock_config.c/.h`) by running the bundled local generator (`scripts/gen_config.py`)
against a locally installed NXP Config Tools. There is NO MCP server for this step.

**Three-layer pin model:**

1. **SoC layer (legality, the CONSTRAINT)** - what signals/IPs exist and where they can
   mux. Board-independent, always available. Source: SoC header, RM IOMUXC tables,
   `chipdocs`, the bundled pin DB.
2. **EVK layer (proven template)** - what NXP's reference board wires up plus a
   known-good `pin_mux.c`. The new-board AUTHORITY only when the deliverable targets
   the EVK; otherwise a starting SUGGESTION.
3. **New/custom board layer (authority)** - what THIS PCB routed each net to. Source:
   the board's own structured artifact (`.ioc`/dts/`.mex`) and its `TARGET_DOCS`.
   Every custom-board pin is validated against the SoC legality layer.

**Generate loop:** derive a validated `pin_info` array -> validate -> generate -> drop
the 4 files. On `ok:false`, regenerate `pin_info` (max 3 rounds), then DOWNGRADE to the
reference example's real config as fallback.

**Environment:** needs Python 3.8+ and a locally installed NXP Config Tools. Lookup
(`config_tools.py`): `--tools-path`, then env `MCUX_CONFIG_TOOLS_PATH`, then a scan of
`C:\NXP`, `C:\Program Files\NXP` / `/opt/nxp`, `~/nxp` for `MCUX_CFG_<version>` folders
(`--tools-version` / `MCUX_CONFIG_TOOLS_VERSION` selects one version exactly, otherwise the
newest is used). An explicit request never falls back to another install, and the result
names the version used.

**Where the data comes from:** the installed Config Tools are the primary source. The engine
asks them to create the starting configuration (`-MCU <mcu> -SDKversion ksdk2_0 -Board <board>
-PartNum <part> -HeadlessTool Pins -ExportMEX`; tried with the requested board, then with an
installed EVK of the same MCU, then with the MCU only; a result is accepted only when it names
the right MCU, because the tool exits 0 with an empty file for an unknown MCU or board). It
replaces the functions list of that configuration by one function holding the requested pins and
keeps the board's clock configurations. Pin names, packages and signals come from the tool's own
data (`C:\ProgramData\NXP\mcu_data_<tool version>\processors\<MCU>\ksdk2_0\<PART>\
signal_configuration.xml`, read by `mcu_data.py`). The bundled files under `data/` (device JSON,
25.09 `.mex` templates, board list) are an offline fallback only; every use of them adds a
warning to the result (`PIN_DATA_BUNDLED`, `TEMPLATE_FALLBACK`, `TEMPLATE_VERSION_MISMATCH`,
`BOARD_SUBSTITUTED`, `BOARD_NOT_USED`, `PACKAGE_MISMATCH`, `DATA_VERSION_MISMATCH`). The result
also carries `configuration` (how the starting point was made, package, board, clock
configuration names) and `pin_data` (installed or bundled).

**Bundled scripts:** `gen_config.py` (CLI wrapper), `config_core.py` (generation
engine: strict request matching, new-configuration flow with template fallback, tool run with
timeout, multi-core collection), `config_tools.py` (tool lookup), `mcu_data.py` (reader for the
tool's installed data), `pin_data.py` (device-data pin/IP matching), `pin_validator.py`
(SoC-legality validation from device data), `pin_check.py` (post-generation check of
pin_mux.c against pin_info and the manifest), `clock_check.py` (static check of the generated
clock_config.c against the manifest's optional structured clock targets), `data/` (offline
fallback: pin DB, board list, templates).

**Why a post-generation check:** Config Tools silently drops requests it cannot honor
(nonexistent pin, IP not on that pin) and exits without a useful error, so `generate_config`
stages are `pin_validation`, `config_tools`, `request_match`, `generation`, `pin_check`,
`clock_check` (only when a manifest is passed), `done`.

**Clock verification:** `clock_check.py` reads the YAML `outputs` block the Config Tools write
for the configuration that `BOARD_InitBootClocks()` calls and compares it with
`board_map.clock_map[*].target` (`id`, `hz`, `tol_pct`, `core`) and `.config`. It is static: it
trusts the values the tool computed and cannot see a wrong crystal value. A file without the
Config Tools layout fails loudly. The board-migrator Phase 6 gate (`journal.py`) runs the same
script only when the manifest has such targets.

**Runtime clock check:** `clock_runtime.py` is the board side of the same targets. `addr` finds
the address of `SystemCoreClock` in the ELF symbol table; the agent halts the core after the boot
code and reads 4 bytes there through the jlink MCP; `compare` checks the value against the
`core:true` target with the same tolerance rules. It proves the firmware ended up with the planned
core clock, not that the crystal is right. It is advisory (journaled as `clock.runtime`), never a
gate.

**Outputs:** `pin_mux.c`, `pin_mux.h`, `clock_config.c`, `clock_config.h`.

### 6.4 mcu-runtime-debug (Phase 7 flash/verify)

**Purpose:** Flash an NXP board and debug its runtime behavior via the jlink MCP server
(SEGGER J-Link, or any probe through the server's OpenOCD / Black Magic backends). It
OWNS the flash + session + capture loop and maps a decoded fault to a lower-layer file;
it DELEGATES the actual fault decode/classification to `cortex-m-debug`.

**Key mechanics:**

- **`runners.yaml`** - reads the build's `runners.yaml` for the device, `.elf`, and
  runners (nothing hardcoded). Drives any probe via `PROBE_TYPE=jlink|openocd|blackmagic`.
- **GDB server bring-up** - starts a GDB server and connects.
- **Serial / UART VCOM capture** - captures the debug-console log over the
  auto-discovered UART/VCOM serial port (where most SDK examples route PRINTF).
- **Breakpoint discipline** - breakpoints at `main`, `HardFault_Handler`, `DefaultISR`.
- **Strict halt-before-command discipline** - a strict session bring-up + halt discipline
  so GDB commands are never issued while the core is running.
- **Fault triage** - triages with `diagnose_crash`, `snapshot`, and `gdb_backtrace`,
  mapping each fault back to a lower-layer file: wrong pin mux, missing clock enable,
  wrong instance base, DMA/IRQ misconfig, or linker/heap/stack sizing.
- **Debug budget on disk** - `scripts/debug_budget.py` keeps the limits (5 iterations, 15
  minutes, two identical failures in a row) in `output/debug/budget.json`, so a new session
  reads the same answer. A stop is sticky until `start --force-new` (a user decision) and is
  journaled as a script-only `debug.budget` event.
- **SVD lookup** - `scripts/svd_find.py` finds the CMSIS-SVD file (project `svd/` folder, then
  `<sdk>/svd/<PART>/<PART>_<core>.xml`) for the jlink MCP `set_svd_path`, so peripheral reads
  decode into named fields. It lists candidates instead of guessing; a missing file is advisory.

### 6.5 cortex-m-debug (Phase 7 fault decode - reached via mcu-runtime-debug)

**Purpose:** The fault-diagnosis authority. Diagnoses hard faults, bus/usage/memmanage/
secure faults, stack overflows, non-firing interrupts, startup hangs, MPU/memory-boundary
violations, cache coherency, and multicore problems on Cortex-M0/M0+/M3/M4/M7/M33/M55.

**Fault registers decoded:** CFSR, HFSR, BFAR, MMFAR, SFSR, plus stacked-register frame
recovery. It classifies the bug-class and maps it to a root cause, then returns that to
`mcu-runtime-debug`, which maps it to a lower-layer file. It is NOT invoked directly by
the orchestrator.

---

## 7. External Interfaces and Dependencies

### 7.1 MCP Servers

| Server | Type | Role | Used by |
|--------|------|------|---------|
| `chipdocs` | streamableHttp | Read-only NXP board/MCU/peripheral reference lookup (authoritative for every NXP fact) | orchestrator, feasibility |
| `mcuxpresso-tools` | (VSCode extension tools) | Project scaffold, discovery, analysis, non-J-Link flash | orchestrator |
| `jlink` | stdio (Node.js) | Flash + runtime debug (GDB server, RTT, fault diagnosis) | mcu-runtime-debug |

### 7.2 Local Toolchain

| Tool | Purpose | Required? |
|------|---------|-----------|
| Git | Clone the skills repository | Required |
| Python 3.8+ | Helper scripts (env check, config/layer parse, pin/clock generator) | Required |
| ARM GCC (`arm-none-eabi-gcc`) | Compile the generated project | Required |
| CMake | Build-system generator | Required |
| Ninja (or Make) | Build backend | Required |
| Node.js (LTS) + npm | Runs the jlink MCP server | Required for flash/debug |
| NXP Config Tools | Pin/clock generation | Required for pin/clock gen |
| SEGGER J-Link software | Probe drivers / DLL | Required for flash/debug |
| pyserial | UART/VCOM debug-console capture | Required for serial log |

### 7.3 Environment Variables

- `ARMGCC_DIR` - toolchain ROOT (folder containing `bin`); the EVK SDK's ARM GCC build
  expects it.
- `MCUX_CONFIG_TOOLS_PATH` / `MCUX_CONFIG_TOOLS_VERSION` - explicit NXP Config Tools folder or
  exact version; without them the newest installed `MCUX_CFG_<version>` is used.
- `PATH` additions - ARM GCC `bin`; optionally the SEGGER J-Link folder (the `jlink` MCP server uses the VS Code
  setting `jlinkMcp.jlink.installDir` instead, which the installer skill sets after the user's yes).

The install probe (`bm.py probe`, Phase 0 Step A0) runs first and installs nothing: it reports the missing
Python packages, VS Code extensions, Node.js, SEGGER J-Link, Config Tools and MCUXpresso Installer, and lists the
MCP tools only the agent can test. Its result is recorded with `journal.py install-probe`; from guards 13
`phase.end 0` needs that event. The preflight check (`bm.py env`; `scripts/check_env.*` are thin wrappers around it)
hard-requires only the core build toolchain: Python 3.8+, ARM GCC, CMake, and Ninja (or Make). It prints `ENV_CHECK_RESULT=ok` (exit 0) or
`ENV_CHECK_RESULT=fail` (exit 30, listing missing essentials). It accepts `--config` so
that a configured toolchain (`tools.*` / `env.*`) is found without PATH discovery.

---

## 8. Data Contracts and Artifacts

### 8.1 migration_config.json (input)

The optional front-load config is the SOURCE OF TRUTH when present; the agent only
prompts for a REQUIRED field that is missing or points to a nonexistent path. Four
top-level objects:

- `project` - identity: `demo_name` (folder under `./output/`), `target_is_evk`.
- `inputs` - migration paths. REQUIRED: `source_project`, `evk_sdk`. OPTIONAL:
  `source_config`, `target_board_config`, `source_docs`, `target_docs`, `evk_design`.
- `tools` - OPTIONAL explicit paths (`arm_gcc_bin`, `cmake`, `ninja`, `python`,
  `config_tools_path`, `jlink`); take precedence over PATH discovery.
- `env` - OPTIONAL session env vars applied only if not already set.
- `additional_hardware` - OPTIONAL array of attached parts (shields, click boards,
  breakouts, displays, external memory/radios) that source + board docs would not reveal.
- `guidelines` - OPTIONAL `files` array of user coding-guideline files. They are joined
  after the shipped default guideline by `scripts/guidelines.py resolve` (later file wins);
  see Section 11.8.

Schema: `board-migrator/references/migration_config.schema.json` (draft-07); template:
`migration_config.example.json`.

### 8.2 Produced Artifacts (under ./output/)

| Artifact | Producer | Purpose |
|----------|----------|---------|
| `analysis/` | Phase 1 | Extracted peripherals, config params, feature inventory |
| `feasibility.md` | mcu-feasibility-assessor | REQUIRED-vs-AVAILABLE table + verdict |
| `layer_map.md` / `layer_map.json` | layer-labeler | Per-file layer classification |
| `migration_manifest.json` | Phase 4 | Machine-readable board0->board1 map (source of truth for hardware facts) |
| `migration_plan.md` | Phase 4 | Human-friendly plan presented at the plan gate |
| `effective_guidelines.md` | `guidelines.py resolve` (Phase 4) | Shipped default guideline plus user guideline files; its SHA-256 is bound to the plan approval |
| `deviations.md` | Phase 7 | Recorded deviations from the guidelines; approved by the user at milestone sign-off |
| `pin_info.json` | Phase 6 | Validated pin_info fed to the generator |
| `pin_mux.c/.h`, `clock_config.c/.h` | pin-clock-config | Generated pin/clock config |
| `migration_log.md` | Phase 7 | Per-milestone work log |
| `fidelity_report.md` | Phase 7.5 | Feature-fidelity reconciliation |
| `README.md` | Phase 8 | Migration summary + test steps + AI notice |
| `debug/` | Phase 7 | Runtime debug logs |

### 8.3 Schemas

- `migration_config.schema.json` - Phase 0 input config.
- `migration_manifest.schema.json` - Phase 4 manifest format.
- `layer_map.schema.json` (in layer-labeler) - Phase 3 layer map.

---

## 9. Control Flow and Hard Gates

The pipeline has a small number of MANDATORY stops that block progress:

1. **Phase 0 preflight stop** - missing toolchain or missing required input aborts.
2. **Phase 2 feasibility gate** - INFEASIBLE warns the user (continue-degraded /
   mitigate / abort).
3. **Phase 4 PLAN GATE (the single plan gate)** - the layer map AND migration manifest/
   plan are presented TOGETHER and confirmed with ONE explicit approval before any file
   is created or edited. Any correction re-emits and re-confirms.
4. **Phase 7 per-milestone sign-off** - ALWAYS stop for a go/no-go after each milestone
   (even build-only with no probe); the user may opt out for the rest of the run.
5. **Phase 7.5 fidelity reconciliation (hard gate)** - every in_scope feature must be
   delivered at full scope; reductions must be user-approved capability gaps. A stub-scan
   blocks milestone sign-off and Phase 7.5.

The only hard exits from the workflow are: a Phase 0 missing tool/input, a Phase 2
INFEASIBLE the user declines, or an unresolvable capability gap the user declines.

---

## 10. Directory and Artifact Layout

```
aefms/                                 # repository root
  README.md                            # getting-started guide
  skills/                              # the seven skills (the release package has them at its top level)
    board-migrator-installer/            # INSTALLER (stand-alone; probe, ask, install after a yes, check)
      SKILL.md
      references/install_guide.md        # probe table, installer command line, pip, Node, jlink extension, MCP settings, J-Link setting, PATH
      scripts/installer.py               # read-only checks: probe / tools / jlink-settings / jlink-path (stdlib only)
    board-migrator/                      # ORCHESTRATOR (Phases 0,1,4,5,7,8 + delegation)
      SKILL.md
      references/
        migration_manifest.schema.json   # Phase 4 manifest format
        migration_config.schema.json     # Phase 0 config schema
        migration_config.example.json    # Phase 0 example config
        phases.md                        # index of the phase files, "working from disk", journal/memory hook table
        phases/phase_0.md ... phase_9.md # one file per phase (phase_7_5.md for 7.5): full execution text
        feature_inventory.schema.json    # Phase 1 analysis/feature_inventory.json format
        hardware_inventory.schema.json   # Phase 1 analysis/hardware_inventory.json format
        critical_rules.md                # full rule text
        error_handling.md                # phase-keyed error table
        journal_and_memory.md            # journal + shared-memory agent protocol
        guidelines/
          embedded_c_guidelines.md       # shipped default embedded C guideline (Phase 5 / 7)
        disclaimer.md                    # the launch notice (one file, shown first, copied into the Phase 8 README)
      scripts/
        requirements.txt                 # Python packages of this skill (jsonschema, pypdf, openpyxl)
        bm.py                            # one cross-platform entry point: env / probe / build / run / config / inputs
        check_env.sh / check_env.bat     # thin wrappers around `bm.py env`
        load_config.py                   # Phase 0 config parse -> KEY=VALUE + env-apply
        parse_source_config.py           # Phase 1 parse .ioc etc. -> pin/peripheral JSON
        build_project.sh / .bat          # thin wrappers around `bm.py build` (raw cmake build + verify .elf/.bin)
        build_env_from_mcux.py           # Phase 7 extract build env from mcux_include.json
        guidelines.py                    # Phase 4 resolve: default + user guideline files -> effective_guidelines.md (+ hash)
        journal.py                       # run journal: resume, guards, approvals
        carry_in.py                      # whole-file byte copy of preserve-marked files + verify (journal gate)
        structure_check.py               # Phase 4 / 7.5 path_map vs source tree and delivered project -> structure_map.md + structure.check event (rule 21)
        init_config.py                   # Phase 0 (bm.py config): find / draft / write migration_config.json, sdk-check against the MCUXpresso repositories (never calls an MCP server)
        stub_scan.py                     # Phase 7 / 7.5 stub scan (rule 16): markers, empty bodies, constant returns -> stub_scan.md
        warning_gate.py                  # Phase 7 / 7.5 compiler warnings of the build log by layer-map action -> warning_gate.md
        check_registration.py            # Phase 7 / 7.5 every authored source file is built -> registration_check.md
        deviations.py                    # Phase 7 parse output/deviations.md, record hashes, approval status
        memory.py                        # shared lessons: sync, begin, propose, skip, search, publish, list, promote
    mcu-feasibility-assessor/SKILL.md    # Phase 2
    layer-labeler/                       # Phase 3
      SKILL.md
      references/                        # layer_taxonomy.md, layer_map.schema.json
      scripts/
    pin-clock-config/                    # Phase 6
      SKILL.md
      references/                        # pin_info_prompt.md
      scripts/                           # gen_config.py, config_core.py, config_tools.py, mcu_data.py, pin_data.py, pin_validator.py, pin_check.py, clock_check.py, clock_runtime.py, data/
    mcu-runtime-debug/SKILL.md         # Phase 7 flash/runtime-verify (scripts/: serial_console.py, debug_budget.py, svd_find.py, requirements.txt with pyserial)
    cortex-m-debug/SKILL.md              # Phase 7 fault decode (via mcu-runtime-debug)
  tests/                               # the test suite of ALL skills (one test_*.py per area, fixtures/)
```

Skills are discovered by the host from its skills folders: `~/.copilot/skills/`,
`~/.claude/skills/`, `~/.agents/skills/` (global), or `./.github/skills/`, `./.claude/skills/`,
`./.agents/skills/` (per-workspace). The six skill folders must sit side by side in one of them.

---

## 11. Cross-Cutting Concerns

### 11.1 No Hardware Guessing

Every hardware fact comes from a user-provided artifact, the docs read in full, or the
read-only `chipdocs` MCP server. Every NXP fact is verified against `chipdocs` before
being written into feasibility, manifest, config, or code. On conflict the agent STOPS
and surfaces it; if `chipdocs` is unreachable the agent discloses that the fact was not
confirmed.

### 11.2 Full-Fidelity Port

No silent scope reduction. Every `in_scope` feature is ported to its `acceptance` scope
- no stub/placeholder/no-op/drop. Reductions flow only through the user-approved
capability-gap gate. `scripts/stub_scan.py` checks this before milestone sign-off and at Phase 7.5:
stub markers, empty function bodies and non-void functions that only return a constant are blocking;
a hook that is empty on purpose carries `/* boardmig: allow-empty reason="..." */` and is shown to
the user. Preserved, generated and build files are skipped, and a finding that exists unchanged in
the source file of an `adapt` file is reported as inherited, not blocking. The scan is a pattern
check; judging full fidelity stays with the Phase 7.5 reconciliation. The result is journaled as a
script-only `stub.scan` event.

Two more scripts check the same milestone. `scripts/warning_gate.py` reads the log of the last build and
sorts every compiler warning by the layer-map action of its file: authored, replaced, or adapted on a
changed line is blocking; preserved, generated and SDK files, and unchanged lines of adapted files, are
information only. It never changes compiler flags, and an approved deviation record is the only waiver.
`scripts/check_registration.py` checks that every authored source file is compiled by the build, from
`compile_commands.json` of the build folder, with a text search of the CMake files as fallback.

Since guards version 4, `journal.py` turns these into gates. `milestone complete` (and the end of Phase
7.5, with a whole-project stub scan) needs a passing `stub.scan`, `warning.gate` and
`registration.check` since the milestone started. Each result is script-only and carries the hash of the
project tree it looked at, so it must match the tree of the last passing build: an edit after the build
means a new build and new checks. The warning gate must have read the log of that build, the plan
approval must still bind `effective_guidelines.md`, and every record in `output/deviations.md` must be
approved by a decision that quotes the record hash. Journals with guards below 4 are not affected.

### 11.3 ASCII-Only Comments in Source

Generated source uses ASCII-only comments (no emoji, Unicode, box-drawing, or smart
quotes; straight quotes, hyphen-minus, and "..." rather than an ellipsis character).

### 11.4 Cross-Platform Path Discipline

Environment variables do not persist between bash blocks, so the agent re-applies build env in each
block. Script and reference paths in every skill are relative to the skill's own directory
(`python scripts/x.py`); there is no `SKILL_DIR` variable and no lookup block. `MIGRATION_CONFIG`
`tools.*` / `env.*` take precedence over PATH discovery.

### 11.5 Graceful Degradation

Optional inputs (source config, target board config, additional hardware) may be absent
- absence is NORMAL, not an error. The agent falls back to init code, then documentation.

### 11.6 Determinism

Pin/clock generation and layer classification are driven by bundled scripts and schemas
so their outputs are reproducible rather than free-form model output.

### 11.7 Session Journal and Shared Memory

Detailed design: `docs/JOURNAL_AND_MEMORY.md`. Agent protocol:
`board-migrator/references/journal_and_memory.md`. Rules 17 and 18.

Two orchestrator-level scripts add run state and cross-run learning without changing any
sub-skill:

| Component | Script | Role |
|-----------|--------|------|
| Session journal | `scripts/journal.py` | Append-only, hash-chained JSONL at `./output/.boardmig/journal.jsonl`. Phase and milestone guards, hash-bound plan approval, verbatim decision recall, resume context pack, flash side-effect record |
| Shared memory | `scripts/memory.py` | Scrubbed Markdown lessons with a candidate / verified / promoted lifecycle, hard-filter search of promoted lessons (SQLite FTS5 ranking only), `sync` of a tool-owned clone of the Git knowledge repository, `publish` to a new review branch, human-only promotion |

Integration points:

- The orchestrator records phase start/end, artifacts, decisions, approvals, and milestone events
  around every phase (hook table in `references/phases.md`).
- Since guards version 5 the run is restartable from disk: the Phase 1 inventories are schema-checked
  artifacts, announced defaults are `assumption` events, `journal.py brief --phase N` prints the compact
  context of one phase, and every `phase.end` writes `.boardmig/checkpoint.txt` plus a script-only
  `phase.checkpoint` event. A worker or a new session needs `resume`, `brief` and one phase file, not the
  chat history.
- Since guards version 8 Phase 1 works from a page index of the user's own documents
  (`scripts/inputs_index.py`, reached as `bm.py inputs`): a deterministic script, not an MCP server
  and not a worker. Each document is stored once by file hash in `./output/inputs_index/` (SQLite with
  full-text search, page by page, resumable); the agent reads the outline, searches and opens single
  pages, and cites document + page. `phase.end 1` needs the script-only `inputs.indexed` event and valid
  citations. The index covers the user's documents; NXP facts still come from `chipdocs`. Derived
  text stays under `./output/` and never goes into shared memory.
- Since guards version 9 BOM and netlist files are parsed by `scripts/inputs_tables.py` (reached as
  `bm.py inputs tables`), also a deterministic script. Each fact of `net_pin_map.json` and
  `hardware_inventory.json` carries a `reliability` value and a citation of the matching kind (page,
  net or refdes); a netlist wins over a schematic PDF. Facts that rest only on a PDF or an unindexed
  document form `unverified_facts.md`, which the plan approval binds by hash; `phase.end 4` and the
  Phase 6 start gate refuse a stale or unbound list.
- Also with guards version 9, `scripts/inputs_sdk.py` (reached as `bm.py inputs sdk`) walks the EVK SDK
  once and stores its structure in `./output/inputs_index/sdk/index.json`: boards, devices with their
  linker and startup files, drivers and examples. It stores paths and names, never file text, and never
  writes into the SDK. The agent looks up the board files and the closest example instead of listing the
  tree; the pick is still confirmed with the MCUXpresso MCP. No gate depends on it: `brief` shows the
  index and `resume` warns when the SDK folder is gone or its version changed.
- Since guards version 10 the migration config needs the user's sign-off. Phase 0 writes or finds
  `migration_config.json`, shows it and stops; `journal.py config-resolved --answer` records the user's
  approving answer with the file hash, and `phase.end 0` is refused without it or when the file changed
  after it. This is the first of three structured stops (config, Phase 4 plan, Phase 7 milestones).
- Since step 6b, bounded work can be handed to a worker (a fresh-context subagent, or the main agent
  inline in a delimited block) through `scripts/handoff.py` (rule 20, `references/handoff.md`). A work
  order lists the inputs with hashes, the paths the worker may write, the protected paths and the
  forbidden actions; the worker returns a `result.json` (done, blocked or needs_decision, outputs with
  hashes, findings, evidence). The main agent keeps every user question, decision, approval and phase
  event (`journal.py --actor worker:<name>` is refused those commands, exit code 5). `handoff.py verify`
  recomputes the hashes, compares the files on disk with a snapshot taken at `create`, audits the journal
  events written meanwhile and can run the phase artifact checks, so a worker's own pass claim is never
  trusted. A question from a worker goes up as `needs_decision`; the main agent asks the user, records the
  answer and re-dispatches with `--supersedes`. Inline execution is first-class because a host may have
  no subagents with MCP access; host notes for Claude Code and Copilot are marked "to be verified on the
  host". Several writers share the journal safely: the lock is re-entrant and stale-safe, and state and
  checkpoint files are written through unique temporary names.
- Since step 6c, the Phase 7.5 fidelity reconciliation has a script check, `scripts/fidelity_check.py`
  (read-only): one table row per `feature_inventory` id, status equal to the approved manifest, delivered
  features with an implementation and evidence (a named source file must exist in the project), capability
  gaps backed by a `capability_gaps` entry, a valid plan approval and deviations, and the whole-project stub
  scan, warning gate and registration check passing on the current tree. `handoff.py create --preset
  fidelity` makes it the first delegated task: a `fidelity_verifier` worker (subagent, or inline) writes
  the report, and `handoff.py verify` runs the same check, so the verdict does not depend on who wrote the
  report. The pilot compared both modes on a fixture and measured the mechanics only; whether a real
  fresh-context model finds stubs the writer missed is not measured.
- Since step 7, `scripts/fidelity_draft.py` drafts the report: it matches the manifest feature ids with the
  journal milestones and with `migration_log.md` and writes `fidelity_report.draft.md` (never the report; it
  refuses that name). Every in_scope row has `delivered` `?` and `TO CONFIRM` cells, and `fidelity_check.py`
  fails such a row (`DRAFT_LEFT`), because the `phase.end 7.5` row check alone would accept any table row
  that names an id. The draft states only what the journal and the log say; whether the code does what the
  acceptance text says stays with the reviewer.
- `bm.py build` journals each build result itself (`src=script`), so a passing
  build is observed rather than claimed; `milestone complete` requires one.
- On start, an existing journal means RESUME: `journal.py resume` prints a bounded context pack
  and the agent continues from it. A flash is never repeated without asking.
- Memory is OFF by default (`memory.enabled=true` turns on the team knowledge repo) and is guidance
  only (PROMOTED lessons); hardware facts still come from `chipdocs`. `memory.py sync` and
  `memory.py begin` run at Phase 0 (begin creates a run branch in its own worktree), every `propose`
  commits a lesson on that branch as it is found, the journal blocks Phases 2, 6, 7.5 and every
  milestone until a lesson or a reasoned `memory.py skip` exists, and `memory.py publish` runs at
  Phase 9 and prints the pull-request link. Publish pushes the run branch only, never the default
  branch; a person reviews the pull request and promotes lessons.
- Preserved (`preserve`) files are carried by `carry_in.py` as whole-file byte copies; `phase.end 7` and
  `phase.start 7.5` re-hash them and block on a missing, retyped or edited file (an approved edit is
  recorded as the decision topic `app_edit:<path>`).

Trust model: the agent invokes these scripts, so the journal is an audit trail and resume aid, not
an enforcement boundary. Facts the scripts compute are tagged `src=script`; agent-reported facts
are tagged `src=agent`. Host-owned enforcement is deferred.

New artifacts under `./output/`: `.boardmig/journal.jsonl`, `.boardmig/run_state.json`,
`.boardmig/memory.json`, `.boardmig/lessons/`.

### 11.8 Coding Guidelines

Rule 19. The shipped default (`references/guidelines/embedded_c_guidelines.md`: scope by layer-map action,
code design, defensive programming with the NXP SDK `status_t` / `kStatus_*` convention,
deviation handling) is joined by `scripts/guidelines.py resolve` with the optional user files from
`guidelines.files` into `./output/effective_guidelines.md`. The result is plain concatenation, so it
is deterministic; a later source wins over an earlier one. The Phase 4 plan lists the guideline
files and the assumptions to be made, and the plan approval is bound to the SHA-256 of
`layer_map.json`, `migration_manifest.json` and `effective_guidelines.md` (a changed guideline file
invalidates the approval). The style applied to a file follows its layer-map action: `preserve`
files are never touched, `adapt` files keep their own style, `author` files follow the SDK style,
`replace` files are shipped as is. Deviations are written to `./output/deviations.md` and approved
by the user at milestone sign-off (decision topic `deviation:<id>`). The guidelines are followed,
not certified: no compliance claim (MISRA, CERT, safety) is made.

### 11.9 Entry and launch notice

`board-migrator` starts from its skill (`SKILL.md`), for example with the `/board-migrator` slash
command. The skill does not search for its folder: the host lists the skills it has, and every
script and reference path in the skill text (`scripts/...`, `references/...`) is relative to the
skill's own directory (no `SKILL_DIR` variable).

The launch notice is one file, `references/disclaimer.md`. The agent's first action is one ask-tool
call whose question is the notice, word for word, followed by `Continue or Stop?` (options Continue
and Stop), and nothing runs before the answer; on Stop it does nothing further and writes no files.
`SKILL.md` Step 0 carries the text so the agent does not have to read a file first; the Phase 8 README and the final report copy it too, and a test compares every use with the
one file. `journal.py disclaimer --answer` records a
script-only `disclaimer.shown` event (hash of the text, host, the answer, outcome `accepted` or
`declined`) once per session. Since guards version 11 it is a gate: `phase.start` and `gate-check` are
refused until the latest event is accepted, and older journals are not gated.

### 11.10 Keeping the structure of the source project (Step 13)

A migration used to start from the SDK example and bend it towards the source, so a reviewer could
not diff the two trees. CRITICAL RULE 21 turns that around: the migrated project keeps the directory
layout, file names, module boundaries and application-level names of the source, and changes them only
where the target forces it. The SDK layout wins only for files the build needs in a fixed place
(startup, linker script, `board/`, `drivers/`, CMake presets).

The plan of record is the optional `path_map` of the manifest. Each entry names a source file, a folder
or a glob and says `kept`, `moved` (target and reason), `replaced` (new file or files and reason) or
`dropped` (reason); the most specific entry wins, and files the layer map drops need none.
`scripts/structure_check.py plan` checks the map against the source tree and the layer map and writes
`structure_map.md` (retention summary, the map, the before and after tree), which the Phase 4 plan gate
shows next to the layer map. `structure_check.py delivered` compares the map with the delivered
project. With guards version 6 `journal.py` runs both inside `phase.end`: a map that does not cover the
source is a warning at Phase 4 (the user decides at the gate), a delivered tree that does not match is a
block at Phase 7.5. `carry_in.py` puts a preserved file where the map says, still as a byte copy.



