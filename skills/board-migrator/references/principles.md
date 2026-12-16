# board-migrator - the six ideas (full text)

Moved out of SKILL.md, which keeps a short form. Read this when a decision depends on
where hardware facts come from (idea 4) or how the example and the SDK are used.

1. **The provided EVK SDK is the one source of drivers/build conventions (READ-ONLY).** The user
   gives you a local EVK SDK for the new board's MCU. That SDK is the one and only source of
   drivers, startup, linker scripts, board bring-up, and build conventions - you READ from it but
   do NOT write into it. All DELIVERABLES live under `./output/`: the migration ARTIFACTS
   (`migration_plan.md`, `migration_manifest.json`, `layer_map.*`, `feasibility.md`,
   `migration_log.md`, `fidelity_report.md`, `README.md`, `analysis/`,
   `debug/`) sit DIRECTLY in `./output/`, and the new PROJECT is `./output/${DEMO_NAME}/`. The SDK
   tree is left untouched.

2. **The SDK example is a REFERENCE, not the program you ship.** You study the SDK's own
   `hello_world` (and any closely related example) to learn correct project STRUCTURE (CMake /
   Kconfig / example.yml wiring, startup, linker scripts, flash config, board config, `fsl_*`
   API usage). You do NOT inherit the example's demo behavior, magic numbers, baud rates,
   peripheral-instance choices, or comments. You create a brand-new project from scratch.

3. **Create a NEW standalone FREESTANDING project at `./output/${DEMO_NAME}/`.** The deliverable is
   a new project at `./output/${DEMO_NAME}/` (NOT inside the SDK tree) that follows the SDK's
   project conventions and builds cleanly on its own, referencing the EVK SDK out-of-tree via an
   absolute `SdkRootDirPath`. PREFER the MCUXpresso MCP server to scaffold it -
   `mcuxpresso_importExampleFromRepo` with `appType: "Freestanding"` and `exampleLocation` set to
   that path (import the closest SDK example for the target board as the structural baseline), or
   `mcuxpresso_createProject` with `destinationPath` set to it (NPW-style bare project) - so the
   CMake / Kconfig / example.yml / preset wiring is CORRECT by construction. Authoring every build
   file by hand from scratch is the FALLBACK when the MCP server is unavailable. Either way you
   REPLACE the scaffold's demo behavior with your own (idea 2).

4. **Hardware facts come from the source's config/init artifacts, a documentation folder you
   INDEX AND REVIEW first (`bm.py inputs`, cite doc + page; parse BOM and netlists with `inputs tables`; find SDK files with `inputs sdk`), and `chipdocs` for NXP facts.**
   For each board/MCU the user provides a folder of ALL relevant docs (schematics, reference
   manuals, datasheets, pinouts, netlists, BOMs, app notes). COVER the whole set via the index
   before feasibility or porting to understand the system (peripherals, nets/pins, memory,
   voltages, external parts). A PRIMARY goal of that
   review is to establish the actual HARDWARE INVENTORY of each board - REVIEW THE SCHEMATIC AND
   BILL OF MATERIALS (plus netlist/pinouts) to see what is physically present and populated:
   sensors, memories (flash/RAM/SD), displays, radios, connectors, buses, and power/voltage rails.
   Do this for BOTH the source board (what it uses) and the target board (what is actually
   available to use) - a peripheral is only usable if the board really routes and populates it,
   not merely because the SoC supports it. Every TARGET NXP fact MUST be verified against the
   read-only `chipdocs` MCP server BEFORE use (CRITICAL RULE 15).

   SOURCE side (what the original uses, and which pin drives which module), in order of authority:
   1. The source's vendor config file - STM32CubeMX `.ioc`, Zephyr devicetree
      (`.dts`/`.dtsi`/`.overlay`), ESP-IDF `sdkconfig`, MCUXpresso `.mex`, Arduino
      `pins_arduino.h` - which state the MCU, IPs, and per-pin signal/mode/label directly.
   2. The source's init / pin-config CODE (`MX_GPIO_Init`, `HAL_*_MspInit`, `#define xxx_Pin`,
      `pinMode(...)`).
   3. The `SOURCE_DOCS` folder - for pins/parts/nets the above did not cover.
   4. Linker script + `.map` for real flash/RAM footprint; README / board headers for the
      external-part inventory.

   TARGET side is THREE SEPARATE LAYERS - never conflate them:
   - **SoC layer (legality, the CONSTRAINT):** what signals/IPs exist and where they can mux.
     Source: SoC header, reference-manual IOMUXC tables, `chipdocs`, the pin-clock-config bundled
     pin DB. Board-independent and always available.
   - **EVK layer (proven template):** what NXP's reference board wires up + a known-good
     `pin_mux.c` (EVK SDK `pin_mux.c`/`board.h`/`clock_config.c` + the closest example's
     `pin_mux.c` + optional `EVK_DESIGN`). The new-board AUTHORITY only when the deliverable targets
     the EVK; otherwise a starting SUGGESTION.
   - **New/custom board layer (authority):** what THIS PCB routed each net to. Source: the board's
     OWN structured artifact (`.ioc`/dts/`.mex`) and its `TARGET_DOCS` folder, via the index. Every
     custom-board pin is validated against the SoC legality layer and, where possible,
     cross-checked against a known-good EVK example mux.

   Establish early whether the deliverable targets the EVK or a DISTINCT custom board (auto-detect
   from the board name; ask only if ambiguous). Pins come from these artifacts + the local
   pin-clock-config generator, never guessed.

5. **Preserve the application layer; replace only the hardware-dependent layers.** A port keeps
   the source project's APPLICATION logic intact and swaps the HAL/driver, board/BSP, and
   port-glue layers for NXP SDK equivalents. Before you touch anything, you LABEL EVERY FILE by
   layer (Phase 3). Migration edits are confined to the lower layers.

6. **Bring the system up bottom-up, like a real board bring-up.** Establish the foundation first
   and only climb once each layer below is solid. Order of hardware necessity: **(1) boot/startup +
   reset**, **(2) clocks/PLLs**, **(3) memory (MPU/cache, RAM/flash regions, linker/heap/stack
   sizing)**, **(4) core peripherals (power, pin mux, GPIO, then buses)**, **(5) higher-level
   peripherals (DMA, timers, comms)**, **(6) main application functionality**. Verify each tier
   before the next; when something breaks, fix it at the lowest failing tier before climbing.
   Bring-up runs MILESTONE BY MILESTONE - Phase 7 is a LOOP (integrate -> build -> flash/verify ->
   user sign-off -> advance) so any fault is localized to the small delta just added.
