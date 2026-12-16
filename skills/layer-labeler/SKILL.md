---
name: layer-labeler
description: Classify every file in an embedded source project into exactly one architectural layer (APPLICATION / HAL/DRIVER / BSP/BOARD / PORT-GLUE / BUILD/CONFIG / THIRD-PARTY) and emit a layer map that decides what is preserved vs replaced vs authored during a migration. Produces layer_map.md + schema-conformant layer_map.json. Standalone, it STOPS as a HARD GATE for explicit user confirmation of every label/action before any file is created or edited; when invoked by the board-migrator orchestrator for Phase 3 it returns after writing the two files, and the same approval is taken at the Phase 4 plan gate.
license: LA_OPT_Online Code Hosting NXP_Software_License
compatibility: Any OS with file access and Python3 (for the scan helper). No toolchain required.
metadata:
  version: "1.0.0"
allowed-tools: Bash(command:*) Read Write Glob Grep AskUserQuestion
---

# Layer Labeler (hard gate)

Walk EVERY file in the source project and classify it into exactly one layer. The layer decides
the migration `action`. This is the board-migrator Phase 3 labeling pass, usable on its own to
audit a codebase before porting.

See `references/layer_taxonomy.md` for the six layer definitions, heuristics, and default actions;
conform the JSON output to `references/layer_map.schema.json`. The scan helper is
`scripts/scan_layers.py`.

Paths: `scripts/...` and `references/...` (and files next to this `SKILL.md`) mean files in this
skill's directory; the skill knows its own scripts. Run a script by that location, for example
`python scripts/scan_layers.py <SOURCE_PROJECT>`, and keep the working directory at the workspace root, because `./output`
lives there. If you do not know where the skill is, ask the host.

## Inputs

- `SOURCE_PROJECT` - the project to classify.
- `DEMO_NAME` - names the working dir. When the orchestrator invokes this skill it passes one; when
  run standalone, CREATE `./output/`
  (`mkdir -p`) before writing any artifact - do not assume it already exists.

- Optional: a DRAFT layer map from `scripts/scan_layers.py` (shipped with this
  skill); run it for a starting set of guesses, else enumerate files directly.
  The draft is a starting point only, never the final map (see Procedure step 1).

## Rules

- ASCII-only in any rationale text.
- End every step in exactly ONE tool call; PERSIST the map to disk rather than narrating it. Never
  emit an analysis-only turn with no tool call - a tool-less turn stalls the run with the runtime's
  "failure in the model's thought process" error; do brief reasoning, then IMMEDIATELY act.
- This is a HARD GATE: no project code is created or edited until BOTH map files exist AND the
  user has explicitly approved the labels/actions (standalone: at the stop below; orchestrated:
  at the board-migrator Phase 4 plan gate).

## Procedure

1. Create `./output/` if it does not exist, then enumerate every file. For a starting draft run:

   ```bash
   python scripts/scan_layers.py <SOURCE_PROJECT> --json ./output/layer_map.draft.json
   ```

   The draft is rule based (file and folder names only, no file content; rules in
   `references/scan_rules.json`, see `references/layer_taxonomy.md`). It is written to
   `layer_map.draft.json`, NOT `layer_map.json`. Its `generated_by` starts with
   `scan_layers.py`; the validator rejects such a map with `LAYER_MAP_UNREVIEWED`, so you MUST
   review every entry, fix the labels, and replace `generated_by` with your own name before
   writing the real `layer_map.json`. Entries marked `ambiguous` need a read of the file. Optional
   flags: `--rules FILE` (extra rules), `--pack NAME` / `--no-vendor` (vendor packs). After the
   review, `scan_layers.py --compare <draft> <final>` writes `layer_map_diff.md` showing where you
   changed the draft.

2. For each file, confirm the layer by reading enough of it to see its DOMINANT responsibility.
   Record `path`, `layer`, `action` (preserve / replace / author / adapt / drop), and a one-line
   `rationale`. When a file straddles two layers (a leaky abstraction), classify by dominant
   responsibility and note it - it usually needs a PORT-GLUE shim, not an application edit.
3. Flag `ambiguous: true` ONLY on files whose layer is genuinely unclear AND where the ambiguity
   changes whether the file gets edited.
4. Emit:
   - `./output/layer_map.md` (human-readable table)
   - `./output/layer_map.json` (machine-readable, schema-conformant)


## Hard gate (ALWAYS confirm when standalone)

Orchestrated exception: when the board-migrator orchestrator invokes this skill for its Phase 3,
write the two files and RETURN without your own stop. The orchestrator presents the layer map
together with the migration plan and takes ONE approval at its Phase 4 plan gate, bound to the
layer map hash in its journal. No project code is created or edited before that approval.

When run standalone, after emitting the two files, PRESENT the map to the user and STOP via
`AskUserQuestion`, asking them to confirm the labels/actions are correct. This is the guard
against editing a file that must be preserved / left untouched - never auto-proceed here
regardless of whether anything looked ambiguous. If the user corrects any label or action, apply
the corrections, RE-EMIT both files, and ask again; loop until the user approves. Only a recorded
approval unlocks downstream phases (manifest / scaffolding / integration).

The edit boundary this enforces: downstream may only create/replace/author/adapt files whose
layer is HAL/DRIVER, BSP/BOARD, PORT-GLUE, BUILD/CONFIG, or the port layer of THIRD-PARTY. Any
change to an APPLICATION-preserve file is a hard STOP requiring explicit user confirmation.
