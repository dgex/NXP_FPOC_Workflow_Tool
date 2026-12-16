# First console demonstration

Use the [installation guide](installation_guide.md). Begin with a new workspace outside the SDK.
These are the commands the agent uses. Set F to the absolute script path. The agent handles
documents, code and approvals according to [the skill](../skills/fpoc/SKILL.md).

```sh
F=/path/to/skills/fpoc/scripts/fpoc.py
python "$F" config draft --board frdmmcxn947 --core cm33_core0 --sdk /path/to/mcuxsdk \
  --demo-name console --feature greeting "Print a greeting at startup" "Observe Hello World on UART after reset"
python "$F" config write
python "$F" config sdk-check --config fpoc_config.json
```

Repeat --feature for multiple behaviors. Review the draft before writing it. Both commands
refuse overwrites. The configuration accepts tools, environment, board documents, attached
hardware, guidelines, indexing, debug budgets and optional memory. See the
[configuration schema](../skills/fpoc/references/fpoc_config.schema.json).

After reviewing the notice and accepting the target configuration, follow
[phase 0](../skills/fpoc/references/phases/phase_0.md). Inspect the indexed SDK.

```sh
python "$F" inputs sdk board frdmmcxn947 --core cm33_core0
python "$F" inputs sdk example --board frdmmcxn947 --find hello_world
python "$F" workflow status
```

Follow each [phase](../skills/fpoc/references/phases.md) in order. For an approved
examples/demo_apps/hello_world baseline, phase 5 provides a local scaffold helper.
For other applications use the selected SDK example and MCUXpresso import instructions.
The checks inspect CMakeCache.txt and compile_commands.json to identify the selected target
and pin and clock sources. Resolve every discrepancy before flashing.

For a later change, reopen the earliest affected phase. Use a separate workspace when
switching boards to avoid mixing CMake caches, firmware and runtime evidence.

## Repeatable SDK regression tests

From the repository root, activate the SDK Python environment with Arm GCC, CMake and Ninja
on PATH and ARMGCC_DIR set. The default suite skips the two physical-target builds unless
FPOC_TEST_SDK points to the extracted SDK.

```sh
FPOC_TEST_SDK=/path/to/mcuxsdk python -m unittest discover -s tests -v
```

The SDK 26.09.00 fixtures build hello_world for frdmmcxn947 cm33_core0 and evkbmimxrt1170 cm7.
They exercise every phase, compare the compiled pins and clocks to fixed expectations, and check
that source edits invalidate completion. Temporary test workspaces use simulated review decisions.
No probe is opened and runtime validation remains pending. Investigate differences in other SDK
releases before changing the expected pin or clock values.
