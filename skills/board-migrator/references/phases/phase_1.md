# Phase 1 - Ingest & parse (STRUCTURED ARTIFACTS + indexed doc-set review)

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 1`).

FIRST, index the documentation set the user supplied (`SOURCE_DOCS`, and `TARGET_DOCS` when
target != EVK, plus the optional `EVK_DESIGN` folder and the `docs` of each `additional_hardware`
item) and review it through the index (step 0) before mapping anything. Cover every document
(schematics, reference manuals, datasheets, pinouts, netlists, BOMs, app notes) to understand the
whole system - peripherals, nets/pins, memory, voltages, and
external parts. A KEY OUTPUT of this review is a HARDWARE INVENTORY per board: work through the
SCHEMATIC and BILL OF MATERIALS (plus netlist/pinouts) to enumerate what is physically present and
populated - sensors, memories (flash/RAM/SD), displays, radios, connectors, buses, and
power/voltage rails - for BOTH the source (what it uses) and the target (what is actually available
to build against). Treat a peripheral as available ONLY if the board really routes and populates
it, not just because the SoC supports it. FOLD in any `additional_hardware` the user declared in
the `MIGRATION_CONFIG` (attached shields, click boards, breakouts, displays, external memory/radios
that the source project and board docs would not reveal) - add each to the inventory and read its
`docs` path if given. For the target NXP board/SoC, also query the `chipdocs` MCP server. Then
extract hardware facts, tracing every fact to a specific artifact (config file, init code,
schematic/BOM/netlist in the doc set, declared additional hardware, or a `chipdocs` lookup).

0. INDEX THE DOCUMENTS (guards 8; a 3000-page manual is never read in full):
   - Build: `python scripts/bm.py inputs build <folder or file>... --role
     <source_docs|target_docs|evk_design|additional_hardware> [--cache "$INDEX_CACHE_DIR"]`
     once per document set. Pass `--cache` only when the config set `index.cache_dir`
     (`INDEX_CACHE_DIR`); there is no shared cache otherwise. Text PDF, HTML, Markdown and text
     are indexed page by page into `./output/inputs_index/`. The text stays on this machine.
     Exit 4 (`INDEX_RESULT=incomplete`): the time budget ended; run the SAME command again, it
     resumes. Exit 3: `pip install pypdf`.
   - Read the result, never skip it: a `needs_ocr` or `error` document and every `WARN` line
     are told to the user; facts taken from them are NOT verified (say so in the summary).
     Ask for a text export, a BOM or a netlist instead of guessing from a scan.
     BOM and netlist files (`.csv`, `.xlsx`, `.net`, ...) are listed as skipped ("not
     page-indexed"): they are the most reliable source for what is populated and how nets
     connect. Parse them with step 0a below; do not read them by eye.
   - Review through the index: `bm.py inputs outline --doc <file> [--grep <word>]` (chapters and
     pages), `bm.py inputs search "<terms>" [--doc <file>] [--role <role>]` (hits with page
     numbers; all terms must match, `--any` for any), `bm.py inputs page --doc <file> --page N
     [--to M]` (at most 5 pages). Open the pages a fact needs and cite them. The index covers
     the user's OWN documents; NXP facts still come from `chipdocs`. When the two disagree,
     stop and ask the user.
   - Record: `python scripts/journal.py --out ./output inputs-indexed` when the
     index is finished (or `inputs-indexed --none` when the user gave no documents).
     `phase.end --phase 1` is blocked without it.
   - Cite: a fact taken from a document carries `{"doc": "<file name or id>", "page": N,
     "note": "<why>"}` (field `citations` of an item in `hardware_inventory.json`, or the
     same object inside a `net_pin_map.json` entry). The guard blocks the phase end when a cited
     document is not in the index, a page does not exist, or a `doc` has no `page`. Facts from
     structured sources (`.ioc`, devicetree, `.mex`, init code) need no page. Check before the
     phase end: `bm.py inputs check-citations ./output/analysis/net_pin_map.json
     ./output/analysis/hardware_inventory.json`.

0a. PARSE THE BOM AND NETLIST TABLES (guards 9; scripts/inputs_tables.py):
   - Build: `python scripts/bm.py inputs tables build <folder or file>... --role
     <role>`. It reads KiCad, Telesis, Protel and IPC-D-356 netlists, CSV or XLSX BOMs (DNP and
     "not fitted" rows are marked not populated; refdes ranges such as `R1-R4` are expanded) and
     stores the result in `./output/inputs_index/tables/`. Check it with `inputs tables status`.
     A table that cannot be parsed is reported as `NOT_PARSED`: tell the user and fall back to
     the PDF, marked unreliable.
   - Look up: `inputs tables net <NET>` (pins on a net), `inputs tables pin <REFDES.PIN>` (net of
     a pin), `inputs tables part <REFDES|value>` (BOM line: value, package, populated or not),
     `inputs tables search "<terms>"`. Answer connectivity and population questions from these
     lookups, never from memory.
   - Reliability: every fact in `net_pin_map.json` and `hardware_inventory.json` carries a
     `reliability` value (guards 9 blocks the phase end without it):
     `netlist` and `bom` (parsed table), `structured` (`.ioc`, devicetree, `.mex`, init code),
     `chip_docs` (the `chipdocs` server), `document` (an indexed text document, cited by page),
     `declared` (the user wrote it in the config), `pdf_unreliable` (read from a schematic PDF),
     `unindexed` (taken from a document that is not in the index). When two sources disagree the
     netlist wins over the PDF; when a netlist and a datasheet disagree, stop and ask the user.
   - Cite by kind: a `netlist` fact cites `{"netlist": "<file>", "net": "<NET>"}`; a `bom` fact
     cites `{"bom": "<file>", "refdes": "<R12>"}`; `document` and `pdf_unreliable` facts cite
     `{"doc": ..., "page": N}`. `check-citations` checks all three forms.
   - Unverified list: facts that rest only on a schematic PDF (`pdf_unreliable`) or an
     unindexed document (`unindexed`) are collected by `bm.py inputs unverified`, which writes
     `./output/analysis/unverified_facts.md` (`UNVERIFIED_COUNT=`, `UNVERIFIED_SHA256=`). The
     user confirms the whole list at the Phase 4 plan gate. Run `inputs unverified --check`
     before the phase end to see the current state. Do not hide a doubtful fact: mark it
     unverified.

0b. INDEX THE EVK SDK STRUCTURE (guards 9; scripts/inputs_sdk.py; information only, no gate):
   - Build once: `python scripts/bm.py inputs sdk build [--sdk "$EVK_SDK"]`. Without
     `--sdk` the SDK folder of the journal is used. The outer folder (with `.west` and `mcuxsdk`)
     and the inner `mcuxsdk` folder both work. It takes a few seconds, writes
     `./output/inputs_index/sdk/index.json` and records STRUCTURE only: paths and names of boards,
     devices, drivers and examples, never the text of an SDK file. The SDK is not changed.
     `ERROR[NOT_AN_SDK]` means the folder holds no `examples/` and `devices/`: ask the user.
   - Look up instead of listing the tree: `inputs sdk board <name>` (board files, cores, the device
     and part it uses, with the linker scripts, startup files and SoC drivers of that device),
     `inputs sdk device <name|part number> [--core cm33_core0]`, `inputs sdk driver <name>`,
     `inputs sdk example --board <id> --find "<words>"` (closest examples, best first),
     `inputs sdk search "<words>"`. A missing SVD file is reported as `SVD_STATUS=not_found`;
     then use `chipdocs` for the registers.
   - `inputs sdk status [--verify]` says whether the index still matches the SDK. A changed SDK
     version shows up as a warning in `journal.py resume`; run `inputs sdk build` again.
   - The index finds candidates fast. The board ID and the example are still confirmed with
     `mcuxpresso_listSupportedBoards` and `mcuxpresso_listSupportedExamples` (Phase 5).
1. Read the source project (or capture the NL idea). Enumerate every file directly
   (Glob; layer labeling is the delegated Phase 3). Extract:
   - Peripherals used (UART, I2C, SPI, GPIO, ADC, timers, DMA, display, SD, USB, ...).
   - Config parameters per peripheral (baud, clock, mode, bit width, IRQ priority, DMA channels,
     periods, GPIO polarity).
   - Functional intent (what the program actually does).
   - The FEATURE INVENTORY (the full-fidelity contract, CRITICAL RULE 16). Decompose the source
     into every DISTINCT user-visible behavior/feature - not just peripherals - and record one item
     per feature: a stable `id`, a full-scope `description` (what it must do, never a reduced
     version), `source_evidence` (the file/function/config it came from), and `acceptance`
     (observable done-criteria that prove it is fully ported, e.g. "SD card mounts and a .log file
     grows across resets", "LCD shows the live sensor value at 10 Hz"). Be exhaustive: log every
     feature the source has (data logging, calibration, error handling/retries, power modes, LED/UI
     feedback, protocol framing, etc.), not only the headline one. This list becomes
     `feature_inventory` in the Phase 4 manifest and is the checklist the delivered project MUST
     satisfy; do not pre-emptively drop or shrink anything here - a feature only becomes a
     capability_gap later through the user-approved gate. Safety mechanisms the source already has
     (watchdog, CRC or checksum checks, memory protection, debug lock, safe-state reactions) are
     features too: list each one here with its acceptance, so it is carried over at full fidelity
     or removed only through the capability-gap gate.
2. Build the SOURCE-side pin->module map from STRUCTURED artifacts, in order:
   - `SOURCE_CONFIG` if present: parse it deterministically. For a STM32CubeMX `.ioc`,
     `python scripts/parse_source_config.py <path.ioc>` emits
     `{mcu, peripherals[], pins[{pin, signal, mode, label}], clocks, params}`. Devicetree /
     sdkconfig / `pins_arduino.h` are parsed analogously (peripheral node -> pins + attached
     part).
   - Else the source's own init / pin-config CODE (`MX_GPIO_Init`, `HAL_*_MspInit`,
     `#define xxx_Pin ...`, `pinMode(...)`).
   - `SOURCE_DOCS` (schematics, reference manuals, datasheets, pinouts, netlists, BOMs, app
     notes), through the index of step 0, for pins none of the above covered.
3. Build the TARGET-side availability from the THREE LAYERS (do not conflate):
   - SoC (legality): the SoC header + the `chipdocs` MCP server + the pin-clock-config bundled
     pin DB - what can mux where.
   - EVK (proven template): the EVK SDK `pin_mux.c`/`board.h`/`clock_config.c` and the closest
     SDK example's `pin_mux.c` (find them with `inputs sdk board` and `inputs sdk example`, step
     0b, when the SDK index exists). If `TARGET_IS_EVK`, this is the new-board authority.
   - New/custom board (authority, only if target != EVK): `TARGET_BOARD_CONFIG` if present
     (parsed like `SOURCE_CONFIG`), else `TARGET_DOCS` (the netlist/pinout in the documentation
     folder is the authority for which SoC pin each net routes to). Validate every custom-board
     pin against the SoC legality layer.
   - Record any source net with NO equivalent on the target as a candidate capability gap.
4. Write the four Phase 1 artifacts to `./output/analysis/`. All four are required:
   `phase.end --phase 1` is blocked while one is missing, empty or invalid.
   - `source_summary.md` - the prose summary (peripherals, parameters, intent).
   - `net_pin_map.json` - valid JSON; annotate each pin fact with its provenance
     (config-file / init-code / netlist / BOM / chipdocs); add `citations` (doc + page) for
     facts taken from an indexed document. With guards 9 every fact also carries a
     `reliability` value and the citation kind that goes with it (step 0a).
   - `feature_inventory.json` - the FEATURE INVENTORY of step 1 as
     `{"features": [{"id", "description", "source_evidence", "acceptance"}]}`
     (optional `"safety": true` on a safety mechanism). Schema:
     `references/feature_inventory.schema.json`. The Phase 4 manifest
     `feature_inventory` is built from it; `validate_artifact.py` reports
     `FEATURE_LOST` when an id is missing from the manifest.
   - `hardware_inventory.json` - the HARDWARE INVENTORY as `{"items": [{"board":
     "source"|"target", "kind", "name", "present", "evidence"}]}` (optional
     `declared`, `notes`, `reliability`, `citations`: `[{"doc", "page", "note"}]`, or a netlist or
     BOM citation). `present` is true only
     when the board routes AND populates the part. Schema:
     `references/hardware_inventory.schema.json`.
   Check them with `python scripts/validate_artifact.py
   feature_inventory ./output/analysis/feature_inventory.json` and
   `... hardware_inventory ./output/analysis/hardware_inventory.json`.
5. Defaults you take without asking (for example the demo name you derived, or a
   source file you chose as the entry point) are announced AND recorded:
   `J assumption --topic <short_name> --text "<the default>" --basis "<document>"`.
   A later session reads them in `J brief`; do not ask again.
