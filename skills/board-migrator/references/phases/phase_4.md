# Phase 4 - Migration manifest (PLAN GATE: layer map + plan, confirmed together)

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 4`).

Using the layer map + net/pin map, build the plan of record. Conform to
`references/migration_manifest.schema.json`. For every TARGET NXP IP/pin/clock fact, consult the
`chipdocs` MCP server (the authoritative NXP reference) in addition to the EVK SDK board files
and `TARGET_DOCS`. Include:
- `source_model` - MCU/board, peripherals, config params, functional intent.
- `feature_inventory` - the FULL-FIDELITY CONTRACT from Phase 1: every distinct source feature with
  `id`, full-scope `description`, `source_evidence`, `acceptance`, and `status`. Default EVERY
  feature to `status: in_scope`. A feature may only be `capability_gap` if it CANNOT be ported as-is
  AND has a matching `capability_gaps` entry with a resolution the user is about to approve at this
  gate - never mark one a gap unilaterally to trim scope.
- `board_map` - board0 -> board1 IP mapping, pin mapping (from the structured artifacts /
  netlist), clock mapping, and per-peripheral parameter carry-through.
  Clock entries stay free text (`domain`, `from`, `to`), but add the OPTIONAL machine-checkable
  fields where the source clock plan and the target board's crystals give a firm number:
  `target` = `{"id": "<output id as the Config Tools name it>", "hz": <number>, "tol_pct": <number,
  default 1>, "core": <true when this is the core clock>}` and `config` = the expected boot clock
  configuration (for example `BOARD_BootClockPLL150M`, or `any`). Read the output ids from a
  generated `clock_config.c` of the target family or from the tool, never guess them: they differ
  per family (`MAIN_clock`, `CPU_clock`, `System_clock`). The user approves these targets with the
  plan. Phase 6 then checks them with `clock_check.py`; entries without `target`/`config` are not
  checked.
- `capability_gaps` - unmatched nets/peripherals/voltage/memory, each with a resolution option and
  a `feature_ids` list naming the `feature_inventory` ids it covers (so every `capability_gap`
  feature is tied to a gap entry).
- `port_glue_plan` - which adapters to author and their signatures.
- `migration_shape` - Shape A (single-app demo: one main .c) or Shape B (layered port: preserve
  app files + author HAL/BSP/PORT-GLUE + register new sources).

Coding guidelines (CRITICAL RULE 19). Before the plan gate, build the effective guidelines:
`python scripts/guidelines.py resolve --config "$MIGRATION_CONFIG"` (leave out
`--config` when there is no config file). It joins the shipped default
(`references/guidelines/embedded_c_guidelines.md`) with the user files from `guidelines.files`
into `./output/effective_guidelines.md` and prints `GUIDELINES_HASH=`. A missing or empty user
file is an error and nothing is written: fix the path, do not skip the file. Then find the "Do
first" facts of the guideline (C standard, target MCU limits, whether the project enforces MISRA
C:2012 or 2025, naming conventions and file organization, existing deviation records, project type)
and write them as ASSUMPTIONS in `migration_plan.md`; record each one too with
`J assumption --topic ... --text ... --basis ...` so a fresh session sees it. Name each assumption by
its topic in the plan (for example `c_standard`): `J resume`, `J brief` and `phase.end 4` print a `WARN:`
line for a recorded assumption the plan does not name, and `J brief` / `J resume` also warn about one
recorded after the plan approval. The warnings never block, but the user approves the plan, not the
journal: re-present the plan when one appears. `validate_artifact.py all` also prints
`WARN[ACCEPTANCE_CHANGED]` when the manifest wording of an in_scope feature's acceptance differs from the
Phase 1 inventory; report it at the gate.
List the guideline files (the default plus every user file) in the plan so the user sees what will
be followed.

Write TWO artifacts to `./output/`:
1. `migration_manifest.json` - the machine-readable plan of record (schema-conformant). Before the
   plan gate, check it (and the layer map) with
   `python scripts/validate_artifact.py all ./output --source-project "$SOURCE_PROJECT"`;
   fix every `ERROR[...]` line and report the `WARN[...]` lines at the gate (needs `pip install jsonschema`).

   Keep the structure of the source project (CRITICAL RULE 21): the manifest carries a `path_map`,
   one entry per source file, folder (`Core/Src/`) or glob, each `kept` (same relative path),
   `moved` (target + reason), `replaced` (target file(s) + reason) or `dropped` (reason); files the
   layer map drops need no entry. The SDK layout wins only for files the build system needs in a
   fixed place (startup, linker script, `board/`, `drivers/`, CMake presets). A new file that
   replaces one source file takes the old name when that makes sense. Run
   `python scripts/structure_check.py plan` and fix every `ERROR[...]` line; it writes
   `./output/structure_map.md` (retention summary, the map, the before and after tree).

2. `migration_plan.md` - a HUMAN-FRIENDLY rendering of the same content for the user to review,
   NOT raw JSON. Present it as prose + tables:
   - a short source-model summary (MCU/board, peripherals, functional intent);
   - a FEATURE INVENTORY table - one row per feature: `id`, description, acceptance criteria, and
     status (in_scope / capability_gap). This is the explicit full-fidelity scope the user is
     approving; call out any feature proposed as a capability_gap (with its reason + resolution) so
     a scope reduction is a CONSCIOUS, approved decision, never a silent one;
   - a `board_map` table with one row per mapping - `source IP/pin/clock -> target IP/pin/clock`
     plus the parameter carry-through (baud, mode, IRQ priority, DMA, ...);
   - a `capability_gaps` list, each with its chosen resolution;
   - the `port_glue_plan` adapters (name + signature + why);
   - the STRUCTURE section from `structure_map.md`: the retention summary (kept / moved / replaced
     / dropped counts and percentages), the before and after tree, and the reason of every `moved`
     and `replaced` entry (CRITICAL RULE 21);
   - the chosen `migration_shape` (A or B) and what it implies;
   - the UNVERIFIED FACTS list (guards 9): run `python scripts/bm.py inputs
     unverified` and show `analysis/unverified_facts.md` as its own list, apart from the plan.
     It holds every fact that rests only on a schematic PDF or an unindexed document. The user
     confirms the list as a whole, or corrects it. A netlist wins over a PDF; when two sources
     disagree, stop and ask. When the list is empty, say so.

This is the SINGLE PLAN GATE: after writing both files, PRESENT the Phase 3 layer map AND
`migration_plan.md` (the proposed mappings, the plan and the structure map) TOGETHER and STOP via `AskUserQuestion` for
one explicit user approval of the labels + mappings/plan before any project is scaffolded or any
code is created/edited. On ANY correction to EITHER the layer map or the plan, update and RE-EMIT
the affected files and re-ask (loop) - never auto-proceed. Only a recorded approval unlocks Phase 5
onward. Record the approval with all three files bound: `J approve --gate plan --answer "<verbatim>"
--artifact output/layer_map.json --artifact output/migration_manifest.json --artifact
output/effective_guidelines.md`. If a guideline file changes afterwards, run `guidelines.py resolve`
again and ask for the approval again; the old approval is no longer valid.

With guards 9 and a non-empty unverified list, bind `--artifact output/analysis/unverified_facts.md`
as a fourth file. `J approve --gate plan` refuses when the list is stale (a fact changed after it
was written) or is not bound, and `phase.end 4` refuses the same way. Re-run `bm.py inputs
unverified`, show the list again and ask again.

At `phase.end 4` (guards >= 6) the journal script runs the same structure check and prints a
`STRUCTURE_CHECK=` line; a path_map that does not cover the source tree is a WARNING there (the
user sees it at the gate), and the check is enforced at Phase 7.5.
