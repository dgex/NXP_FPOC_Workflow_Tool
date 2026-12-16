# NXP FPOC Workflow Tool

Build an industrial MCU demonstration from a requirement and an NXP EVK or FRDM board. The seven
skills guide an agent through a single full workflow. Python scripts check the selected SDK,
build the project and track each feature through functional acceptance.

**This local adaptation of Board Migrator 1.0.0 includes NXP proprietary software.**
See [LICENSE.txt](LICENSE.txt) and [the AI addendum](LICENSE_ADDENDUM.txt).
The supplied SPDX file describes the upstream package. The [release build](docs/release.md)
adds an SPDX inventory of the adaptation and SHA-256 checksums.

## Quick install

1. Download the **NXP_FPOC_Workflow_Tool ZIP**. Leave it zipped.
2. Open a local agent in Codex, Claude Code or GitHub Copilot and paste this request.

   > Install NXP FPOC from the ZIP in my Downloads folder. Extract it, follow INSTALL.md
   > and prepare this computer for firmware builds.

3. Review the proposed changes. Restart the host if prompted, then open a new demo folder.

The agent needs local file and command access and Python 3.10 or newer. It can reuse existing
NXP tools. You can install FPOC alongside Board Migrator. See the
[manual setup and maintenance guide](docs/installation_guide.md) for details.

## Start a demonstration

Invoke `$fpoc` in Codex or `/fpoc` in Claude Code or Copilot.

> Use my FRDM-MCXN947 with cm33_core0 and the SDK in /path/to/mcuxsdk.
> Show a startup greeting on the debug UART. Verify the greeting after each reset.

The agent drafts [fpoc_config.json](skills/fpoc/references/fpoc_config.example.json) from the
request. Supply the board revision, wiring, documents and external hardware when available.
You review the target, test criteria and implementation plan before firmware work.

```text
demo/
  fpoc_config.json
  requirements/                  optional specifications
  target_board_docs/             schematic, netlist, BOM and manuals
    additional_hardware_docs/    modules and transceivers
  output/
    analysis/                    hardware evidence and requirements
    feasibility.md
    application_plan.json
    fpoc_plan.md
    fpoc_manifest.json
    console/                     standalone firmware, build and README
    validation.md                actual results per requirement
    demonstration.md
```

The shared MCUXpresso SDK stays external and read-only. The baseline and final builds
use CMake presets. An ELF establishes compilation. Hardware verification requires observed
results, evidence and sign-off. Unavailable hardware stays **pending** in the final matrix.

See the [walkthrough](docs/getting_started.md), [architecture](docs/ARCHITECTURE.md),
[phase sequence](skills/fpoc/references/phases.md) and [resume instructions](docs/JOURNAL_AND_MEMORY.md).

For a console demonstration on the FRDM-MCXN947 or RT1170 EVKB see the
[hardware pilot](docs/hardware_pilot.md).

Run repository tests with `python -m unittest discover -s tests -v` after installing the Python dependencies.
