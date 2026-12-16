# board-migrator - File structure reference

Moved out of SKILL.md. One line per file of the skill.

```
board-migrator/                     # ORCHESTRATOR (Phases 0,1,4,5,7,8,9 + delegation)
  SKILL.md                          # This file
  references/
    migration_manifest.schema.json  # Phase 4: manifest format (+ human-friendly migration_plan.md emitted alongside)
    migration_config.schema.json    # Phase 0: OPTIONAL migration config JSON schema (inputs/tools/env front-load)
    migration_config.example.json   # Phase 0: example config (omits source_config/target_board_config - shows they are optional)
    feature_inventory.schema.json   # Phase 1: analysis/feature_inventory.json format (checked by validate_artifact.py and the Phase 1 gate)
    hardware_inventory.schema.json  # Phase 1: analysis/hardware_inventory.json format (what each board really has populated)
    phases.md                       # Index of the phase files + "working from disk" + the journal/memory hook table
    phases/phase_0.md ... phase_9.md  # One file per phase (phase_7_5.md for 7.5): the full execution text
    journal_and_memory.md           # Session journal + shared memory protocol (rules 17-18): exact commands and when to run them
    handoff.md                      # Hand-off protocol (rule 20): work order, result, verify, inline fallback, host notes
    disclaimer.md                   # The launch notice (one file: SKILL.md, Phase 8 README and final report take it from here)
    work_order.schema.json          # handoff.py: the contract given to a worker
    handoff_result.schema.json      # handoff.py: the result a worker returns
    guidelines/embedded_c_guidelines.md  # Phase 4-7: shipped default coding guideline (rule 19)
  scripts/
    requirements.txt                # Python packages of this skill: jsonschema, pypdf, openpyxl (pip install -r)
    journal.py                      # All phases: hash-chained run journal - init/resume/brief/gate-check/decision/assumption/approve/milestone/disclaimer
    handoff.py                      # Phases 1,2,3,6,7,7.5: work order for a worker (subagent or inline) + verify of its result (rule 20)
    carry_in.py                     # Phase 7: whole-file byte copy of preserve-marked files + verify (checked by the journal gates)
    structure_check.py              # Phase 4 / 7.5: path_map vs source tree and delivered project -> structure_map.md + structure.check event (rule 21)
    guidelines.py                   # Phase 4: default guideline + user files -> output/effective_guidelines.md (hash bound to the plan approval)
    stub_scan.py                    # Phase 7 / 7.5: stub scan (rule 16) -> output/stub_scan.md + stub.scan event
    warning_gate.py                 # Phase 7 / 7.5: compiler warnings of the build log by layer-map action -> output/warning_gate.md + warning.gate event
    check_registration.py           # Phase 7 / 7.5: every authored source file is built -> output/registration_check.md + registration.check event
    fidelity_draft.py               # Phase 7.5: drafts fidelity_report.draft.md (leads and TO CONFIRM cells; never the report)
    fidelity_check.py               # Phase 7.5: checks fidelity_report.md against the manifest, plan approval and quality gates (read-only; also run by handoff.py verify)
    deviations.py                   # Phase 7: parse output/deviations.md, hash each record, approval status (journal gate and warning gate)
    memory.py                       # Shared lessons: sync/begin/propose/skip/search/publish/list/promote/validate + the scrubber (git only in sync, begin, propose, publish)
    bm.py                           # ONE cross-platform entry point: where (find a skill folder), env (Phase 0 preflight), probe (Phase 0 install probe, installs nothing; the board-migrator-installer skill installs), build (Phase 7 build + verify), run (any script with the migration config applied), config (see init_config.py)
    init_config.py                  # Phase 0: find / draft / write the migration config, check the EVK SDK registration (bm.py config)
    check_env.sh / check_env.bat    # thin wrappers: find Python 3, then run `bm.py env`
    load_config.py                  # Phase 0: parse the OPTIONAL migration config -> shell-eval-safe KEY=VALUE + env-apply lines
    parse_source_config.py          # Phase 1: parse .ioc (etc.) -> normalized pin/peripheral JSON
    inputs_index.py                 # Phase 1: page index of the user's documents (bm.py inputs build|search|page|outline|cite|check-citations)
    inputs_tables.py                # Phase 1: BOM and netlist parser, reliability, unverified list (bm.py inputs tables ..., inputs unverified)
    inputs_sdk.py                   # Phase 1: structure index of the EVK SDK, no file text (bm.py inputs sdk build|status|board|device|driver|example|search)
    build_project.sh / .bat         # thin wrappers: find Python 3, then run `bm.py build` (cd into the project, apply mcux_include.json env, raw cmake build + VERIFY .elf/.bin; log -> <project>/<config>/build.log)
    build_env_from_mcux.py          # Phase 7: reads ARMGCC_DIR/SdkRootDirPath/MCUX_VENV_PATH from mcux_include.json (used by bm.py build)


# Sibling sub-skills (own their phase; invoked by the orchestrator or standalone):
mcu-feasibility-assessor/SKILL.md   # Phase 2
layer-labeler/SKILL.md              # Phase 3 (+ references/layer_taxonomy.md, layer_map.schema.json)
pin-clock-config/SKILL.md           # Phase 6 (+ references/pin_info_prompt.md + scripts/gen_config.py, config_core.py, pin_validator.py, data/)
mcu-runtime-debug/SKILL.md        # Phase 7 flash/runtime-verify step (pyserial is listed in its own requirements file)
cortex-m-debug/SKILL.md             # Phase 7 fault decode/classification (consulted BY mcu-runtime-debug, not the orchestrator directly)
```


> The documentation folders (`SOURCE_DOCS` / `TARGET_DOCS` / optional `EVK_DESIGN`) are indexed
> page by page (`scripts/inputs_index.py`; PDF needs `pypdf`) and reviewed through the index; every
> fact taken from them cites document + page. BOM and netlist files are parsed (`inputs tables`), every
> fact carries a `reliability` value, and facts that rest only on a schematic PDF are listed for the
> user to confirm at the plan gate. For NXP board/SoC/peripheral facts, the `chipdocs`
> MCP server is the authoritative read-only reference.

> Pin/clock generation runs locally: the `pin-clock-config` skill bundles the generation engine
> (`scripts/config_core.py` + `scripts/pin_validator.py` + `scripts/data/`) and a CLI wrapper
> (`scripts/gen_config.py`). It needs only Python 3.8+ and a locally installed NXP Config Tools
> (auto-detected under `C:\nxp\MCUX_CFG_*` / `/opt/nxp/MCUX_CFG_*`, or set `MCUX_CONFIG_TOOLS_PATH`).
> There is NO MCP server to register or launch for pin/clock config.
