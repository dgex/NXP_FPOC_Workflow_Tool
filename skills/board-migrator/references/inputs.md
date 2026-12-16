# board-migrator - Inputs

Moved out of SKILL.md. The skill text keeps only the two required inputs.

Two inputs are REQUIRED. The rest are structured, machine-readable artifacts - use whichever the
project actually has. If a required input is missing or ambiguous, ask for it (one question at a
time) before proceeding past Phase 0.

OPTIONAL - front-load everything with ONE config file (JSON-first, interactive fallback):
0. `MIGRATION_CONFIG` - path to an OPTIONAL JSON file (see
   `references/migration_config.schema.json`, with `references/migration_config.example.json` as a
   template) that supplies all of the below in one place: the project identity (`DEMO_NAME`,
   `TARGET_IS_EVK`), the input paths (`inputs.*`), explicit toolchain paths (`tools.*` - ARM GCC,
   CMake, Ninja/Make, Python, NXP Config Tools, J-Link), environment variables (`env.*`) to
   apply to the local runtime for the session if not already set, and an OPTIONAL
   `additional_hardware` array declaring extra attached parts (shields, click boards, breakouts,
   displays, external memory/radios) that the source project and board docs would not otherwise
   reveal. When present, this file is the SOURCE OF TRUTH and the agent does NOT prompt for
   anything it provides - it only prompts for a REQUIRED field that is missing or points to a
   nonexistent path. When ABSENT, Phase 0 drafts one from the workspace root (`bm.py config`), it is
   written there and the user signs it off (Accept as is, Change something or I'll modify it myself;
   there is no decline). A PARTIAL
   file is valid: only `inputs.source_project` + `inputs.evk_sdk` are required; every other field
   (including `inputs.source_config` / `inputs.target_board_config` / `additional_hardware`) is
   optional and a missing optional field is NORMAL, not an error. Phase 0 loads it via
   `scripts/load_config.py`.

   The config may also carry an OPTIONAL `memory` section (`repo_url`, `publish`, `pr_link_template`,
   `scrub_terms`, `enabled`, `repo_path`, `cache_dir`) that tunes shared lesson memory (rule 18). Memory is OFF by
   default; add `"memory": { "enabled": true, "repo_url": "<git URL>" }` to `migration_config.json` to
   use your team's knowledge repo (it needs SSH access to that Git server; the repo is cloned for you;
   there is no default URL, and without `repo_url` or `repo_path` memory stays off);
   `BOARDMIG_MEMORY=off` forces it off.

REQUIRED:
1. `SOURCE_PROJECT` - path to the original project (or a natural-language idea, if no code).
2. `EVK_SDK` - local path to the new board MCU's EVK SDK (the only SDK used).

STRUCTURED ARTIFACTS (machine-readable; use those present):
3. `SOURCE_CONFIG` - the source's own machine-readable hardware config, if any: STM32CubeMX
   `.ioc`, Zephyr devicetree (`.dts`/`.dtsi`/`.overlay`), ESP-IDF `sdkconfig`, MCUXpresso
   `.mex`, Arduino `pins_arduino.h`, or the source's linker/`.map`. Often lives INSIDE
   `SOURCE_PROJECT` - auto-detect it there before asking.
4. `TARGET_BOARD_CONFIG` - the new/custom board's own structured artifact (its `.ioc`/dts/`.mex`),
   when the deliverable targets a DISTINCT custom board rather than the EVK.
5. `SOURCE_DOCS` - path to a folder of ALL relevant documentation for the SOURCE board/MCU
   (schematics, reference manuals, datasheets, pinouts, netlists, BOMs, app notes). Index and
   review it (Phase 1) to understand the system before feasibility/porting; use it to resolve pins,
   parts, and nets the config file and init code did not cover.
6. `TARGET_DOCS` - path to a folder of ALL relevant documentation for the TARGET/custom board/MCU
   (same kinds of files), when target != EVK. Indexed in Phase 1; the netlist/pinout is the authority
   for which SoC pin each net routes to. (For NXP board/SoC/peripheral facts, the `chipdocs` MCP
   server is also available and authoritative.)
7. `EVK_DESIGN` (OPTIONAL) - a separate folder of the EVK's own board design files, if supplied.
   Supplements the EVK SDK board files as the EVK-layer source.

Also establish `DEMO_NAME` (the freestanding project is created at `./output/${DEMO_NAME}/`; the
migration artifacts sit directly in `./output/`). Default it from the source project's purpose and
ANNOUNCE it (e.g. `lpuart_gps`, `elcdif_sdcard`). And establish


`TARGET_IS_EVK` (auto-detect by comparing the requested board name to the EVK board name in the
SDK; ask only if ambiguous) - this decides whether the EVK layer is the new-board authority or
just a proven template/suggestion.

> These inputs are loaded and validated in Phase 0; see `references/phases/phase_0.md` for the
> exact preflight sequence and `references/migration_config.schema.json` for the config format.
