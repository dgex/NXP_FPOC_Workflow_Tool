# board-migrator - Build and project tooling

Moved out of SKILL.md.

The `mcuxpresso-tools` MCP server (the VSCode MCUXpresso extension's tools) handles project
lifecycle, flash, and analysis; the raw `cmake` flow handles the BUILD. Split of responsibilities:

- **Scaffold (Phase 5):** `mcuxpresso_importExampleFromRepo` / `mcuxpresso_createProject` (validate
  the board + closest example with `mcuxpresso_listSupportedBoards` / `mcuxpresso_listSupportedExamples`).
- **Discovery (Phase 0):** `mcuxpresso_listToolchains` (ARM GCC path), `mcuxpresso_listRepositories`
  (EVK SDK registered), `mcuxpresso_listDebugProbes`; install tools only for the SDK and a missing toolchain.
- **Feasibility (Phase 2):** `mcuxpresso_openImageInfo` / `mcuxpresso_openLinkerScript` for real
  memory-region + image-size numbers on the AVAILABLE side.
- **BUILD (Phase 7): raw `cmake --build --preset` ONLY.** `mcuxpresso_buildProject` does NOT surface
  compiler diagnostics to the agent (it returns a generic "build failed, see terminal"), so the
  Phase 7 loop - which depends on reading and fixing errors - MUST use the raw `cmake` flow. Read the
  env it needs (`ARMGCC_DIR`, `SdkRootDirPath`, the MCUX venv on `PATH`) from the project's
  `mcux_include.json` and re-apply it each bash block (env vars do not persist, CRITICAL RULE 10).
- **Flash (Phase 7):** the `jlink` MCP server is the flash + runtime-verify path (see
  `mcu-runtime-debug`, which drives any probe via `PROBE_TYPE=jlink|openocd|blackmagic`).
  `mcuxpresso_programFlash` / `mcuxpresso_eraseFlash` are an additional non-J-Link flash option.
