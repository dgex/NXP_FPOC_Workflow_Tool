# Phase 9 - Publish lessons (skipped when memory is off)

Part of the board-migrator phase details. Index and the journal/memory hook table: `../phases.md`. Rule numbers refer to `../critical_rules.md`. A fresh session needs only this file plus `../critical_rules.md` (see `journal.py brief --phase 9`).

The lessons were written as the run went (`M begin` at Phase 0, `M propose` committing each one on the
run branch). Phase 9 only hands them over:

1. `J gate-check --phase 9`, then `J emit phase.start --phase 9`.
2. `python scripts/memory.py publish --out ./output` (add `--pr-link-template "$MEMORY_PR_LINK_TEMPLATE"` when
   `MEMORY_PR_LINK_TEMPLATE` was printed) - re-scrubs and validates every lesson, commits any
   stragglers, pushes the run branch `lessons/run-<id>-<date>` (never the default branch, never forced),
   journals `memory.publish`, and prints `PUBLISH_BRANCH=` and `PUBLISH_PR_LINK=`.
3. Give the user the pull-request link. When the line `PUBLISH_PR_LINK_SOURCE=template` or `=builtin` is
   printed, say the link was built from the repository URL and should be checked. The agent never opens or merges the
   pull request and never promotes a lesson - a human reviews it.
4. If `PUBLISH=failed` (no network, push refused, a lesson failed validation) the run branch stays local;
   report it once, give the branch name and the reason, and finish. Re-running `publish` later retries.
5. `J emit phase.end --phase 9` (blocked until `memory.publish` is journaled). With memory off:
   `J emit phase.skip --phase 9 --kv reason="memory disabled"`.
