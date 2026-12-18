---
name: fpoc-feasibility-assessor
description: Assess whether an embedded workload fits on a target NXP MCU/board before any implementation. Builds a REQUIRED-vs-AVAILABLE resource envelope (flash, RAM/SRAM + external memory, pins/GPIO, peripheral instance counts, special features, voltage) from REAL artifacts (example map and linker sizes, EVK SDK linker scripts and board files, SoC datasheet/part number, and the target documentation set) and emits a FEASIBLE / FEASIBLE-WITH-MITIGATIONS / INFEASIBLE verdict with a per-dimension table. On a hard blocker it STOPS and warns the user (continue-degraded / mitigate / abort). Invoked standalone for a fit check, or by the fpoc orchestrator as its Phase 2 gate.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Any OS with file access. No toolchain required beyond reading artifacts; ARM GCC / CMake only needed if you also build.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read Write Glob AskUserQuestion mcp__chipdocs__* mcp__mcuxpresso-tools__mcuxpresso_openImageInfo mcp__mcuxpresso-tools__mcuxpresso_openLinkerScript mcp__mcuxpresso-tools__mcuxpresso_listRepositories mcp__mcuxpresso-tools__mcuxpresso_listSupportedBoards
---

# MCU Feasibility Assessor (early gate)

Decide whether a workload is even feasible on the target NXP board/EVK before investing effort in
planning, config generation, or code. This is the fpoc Phase 2 gate, usable on its own.

## Inputs

Both the requirements (REQUIRED side) and the target EVK SDK (AVAILABLE side) are MANDATORY - a
feasibility verdict cannot be produced from only one side. If either is missing, `AskUserQuestion`
for it rather than guessing a limit or a footprint.

- Read fpoc_config.json, output/analysis/feature_inventory.json, hardware_inventory.json and net_pin_map.json.
- For an FPOC run with approved planning documents, read output/analysis/document_review.json.
  Check the cited pages and address each finding by ID (for example [D1]) in feasibility.md.
- `EVK_SDK` - REQUIRED: the target MCU's EVK SDK (linker scripts + board files = AVAILABLE side).
- Target documentation set (`TARGET_DOCS` / `EVK_DESIGN`) and SoC datasheet/part number. The
  board name / SoC part number is the lookup key for the `chipdocs` MCP server (see "Verify the
  target with chipdocs"). If it is not given, derive it from the EVK SDK board files and confirm it
  with the user via `AskUserQuestion`; never guess a part number.
- `DEMO_NAME` - names the project dir (`./output/${DEMO_NAME}/`); the feasibility artifacts sit
  directly in `./output/`. When run standalone, CREATE `./output/` (`mkdir -p`) before writing any
  artifact - do not assume it already exists.


## Rules

- Every number must come from a REAL artifact - never fabricate a limit or a capacity. If a real
  limit cannot be determined from the artifacts, say so and `AskUserQuestion` rather than guessing.
- Read through the supplied documentation set before judging feasibility.
- Every NXP hardware fact on the AVAILABLE side (part number, package, memory sizes, instance
  counts, pins, special features, voltage) must be verified against the read-only `chipdocs` MCP
  server (fpoc target check), not stated from memory or inference.
- End every step in exactly ONE tool call; PERSIST the verdict to disk (`feasibility.md`) rather
  than narrating it. Never emit an analysis-only turn with no tool call - a tool-less turn stalls
  the run with the runtime's "failure in the model's thought process" error; reason briefly, then
  IMMEDIATELY act.

## Verify the target with chipdocs (step 0)

Before assessing any dimension, identify and verify the target using the `chipdocs` MCP server
(tools matching `mcp__chipdocs__*`; discover the available tool names at runtime, do not assume
them).

1. Resolve the board and SoC: confirm the exact part number, package, core(s) and that the board
   maps to that SoC. Compare against the part number the user gave and the EVK SDK board files.
2. If `chipdocs` disagrees with the user, the SDK, or a local document, STOP and surface the
   conflict via `AskUserQuestion`. Do not silently pick one.
3. Record the result in the "Verified target" header of `feasibility.md` (see Verdict).

For each dimension below, query `chipdocs` for the AVAILABLE-side SoC facts and cross-check them
against the local artifacts:

| Dimension | Ask `chipdocs` for | Cross-check against |
|---|---|---|
| Flash | On-chip flash size, or none (external only) | EVK linker script memory regions |
| RAM / SRAM | SRAM sizes, TCM / OCRAM split | Linker script regions |
| External memory | Supported interfaces (FlexSPI, SEMC, ...) | Docs set: is the part populated on the board? |
| Pins / GPIO | Package pin count, muxable pins | Board netlist / `EVK_DESIGN` |
| Peripherals | Instance counts per IP (UART, SPI, I2C, CAN, ADC channels, DMA channels) | SDK `fsl_*` drivers present |
| Special features | Display controller, USB, SDIO, Ethernet, crypto | Docs set |
| Voltage | IO voltage domains and limits | Schematic |

A part the SoC supports but the board does not populate or route is still NOT available.

**If `chipdocs` is unreachable or returns nothing:** retry once, then fall back to the user's
documentation set and the EVK SDK and CONTINUE. Mark every fact that fell back as
"NOT confirmed via chipdocs" in the `Source` column, and add a disclosure line to the verdict
section. Never present an unconfirmed fact as verified.

## Procedure

Build a REQUIRED-vs-AVAILABLE envelope, comparing what the application needs against what the new
board + EVK actually provide. Assess each dimension:

- **Flash / code memory** - REQUIRED: baseline image size (from its `.map`/linker output, or a
  reasoned estimate for an NL idea). AVAILABLE: the EVK SDK linker script memory regions + SoC
  flash size. Flag if the image will not fit (account for the flash config block / boot header).
- **RAM / SRAM (+ external SDRAM/PSRAM)** - REQUIRED: static footprint + heap/stack +
  framebuffers. AVAILABLE: on-chip SRAM regions from the linker script, plus external SDRAM/PSRAM
  ONLY if the documentation set / `EVK_DESIGN` shows it populated and the SDK config enables it.
- **Pins / GPIO** - REQUIRED: pin count from the net/pin map. AVAILABLE: exposed/muxable pins on
  the new board + EVK (from the documentation set / `EVK_DESIGN` and SDK board files).
- **Peripherals & instance counts** - REQUIRED: each IP the application needs and how many instances
  (e.g. 3x UART, 2x SPI). AVAILABLE: the SoC's instances and the `fsl_*` drivers present.
- **Special features** - display controller (eLCDIF / LCDIC / dc-fb), USB, SDIO/SD card, DMA
  channels, ADC channels/resolution, crypto, Ethernet, etc.
- **Voltage / electrical** - flag 5V-vs-3.3V or other level mismatches visible in the docs.

When the `mcuxpresso-tools` MCP server is available, use it for the AVAILABLE-side MEMORY numbers
instead of hand-parsing: `mcuxpresso_openLinkerScript` surfaces the target board's memory regions,
and `mcuxpresso_openImageInfo` (on a built reference example) breaks the image into per-section
memory + stack usage. `mcuxpresso_listSupportedBoards` / `mcuxpresso_listRepositories` confirm the
board ID + that the EVK SDK is registered. These are conveniences on top of the linker-script/`.map`
reads - the "every number from a REAL artifact" rule still applies.

## Verdict


Write `./output/feasibility.md` and emit one of the verdicts below. The file contains:

- A "Verified target" header: board, SoC, part number, package, and `chipdocs` status
  (`confirmed` / `partial` / `unreachable`).
- A REQUIRED-vs-AVAILABLE table with the columns Dimension, REQUIRED, AVAILABLE, Verdict, Notes
  and Source. `Source` is one of `chipdocs`, `linker`, `docs`, `sdk`, `user`, or
  `NOT confirmed via chipdocs`.
- The verdict, plus a disclosure line when `chipdocs` status is not `confirmed`.

Verdicts:


- **FEASIBLE** - everything fits; auto-proceed (return to orchestrator Phase 3).
- **FEASIBLE WITH MITIGATIONS** - shortfalls with a real workaround (reduce framebuffer /
  resolution, external part, move data to external memory, drop a non-essential feature). Record
  each as a `capability_gap`, ANNOUNCE it, and proceed.
- **INFEASIBLE** - a hard blocker (image will not fit, a required peripheral is absent, not enough
  pins, no external memory for a required framebuffer). STOP and WARN via `AskUserQuestion`,
  stating the specific shortfall(s) and asking whether to: (a) continue with a reduced/degraded
  scope, (b) choose a specific mitigation, or (c) abort. Do not proceed past this gate on a hard
  blocker without the user's explicit decision.

When called by the orchestrator, fold every confirmed shortfall into the Phase 4 manifest's
`capability_gaps` so it is not re-assessed later.
