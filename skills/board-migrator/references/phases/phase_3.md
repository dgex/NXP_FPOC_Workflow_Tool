# Phase 3 - LAYER LABELING PASS -> delegate to `layer-labeler`

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 3`).

Classify EVERY source file into exactly one layer (APPLICATION / HAL/DRIVER / BSP/BOARD /
PORT-GLUE / BUILD/CONFIG / THIRD-PARTY) to decide what is preserved vs replaced vs authored.
DELEGATE this phase: activate the `layer-labeler` skill, which owns the taxonomy + schema and
writes `./output/layer_map.md` + `layer_map.json`.

The skill may start from a rule based draft (`scan_layers.py --json ./output/layer_map.draft.json`).
The draft is only a guess from file and folder names. Review every entry, then write the real
`layer_map.json` with your own `generated_by`. While `generated_by` still starts with
`scan_layers.py`, `validate_artifact.py` fails the map with `LAYER_MAP_UNREVIEWED`.

Phase 3 does NOT stop on its own. Produce the layer map and CONTINUE to Phase 4 - the map is
presented and approved TOGETHER with the migration plan at the single Phase 4 plan gate (no
standalone `AskUserQuestion` here). No project code is created or edited before that combined Phase
4 approval. The confirmed map is the source of truth for the edit boundary enforced in Phases 5-7.
(If a file's layer is genuinely ambiguous in a way that changes whether it gets edited, that is a
normal material-ambiguity question per the Interaction model - ask it as it arises; it is not the
plan gate.)
