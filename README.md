# NXP FPOC Workflow Tool

Build an industrial MCU demonstration from a requirement and an NXP EVK or FRDM board. The seven
skills guide an agent through a single full workflow. Python scripts check the selected SDK,
build the project and track each feature through functional acceptance.

**This local adaptation of Board Migrator 1.0.0 includes NXP proprietary software.**
See [LICENSE.txt](LICENSE.txt) and [the AI addendum](LICENSE_ADDENDUM.txt).
The release ZIP includes SPDX inventories for the upstream package and this adaptation,
plus SHA-256 checksums for the packaged files.

## Quick install

1. Download the **NXP_FPOC_Workflow_Tool ZIP**. Leave it zipped.
2. Open a local agent in Vero Coder, GitHub Copilot, Codex or Claude Code and paste this request.

   > Install NXP FPOC from the ZIP in my Downloads folder. Extract it, follow INSTALL.md
   > and prepare this computer for firmware builds.

3. Review the proposed changes. Restart the host if prompted, then open a new demo folder.

The agent needs local file and command access and Python 3.10 or newer. It can reuse existing
NXP tools. You can install FPOC alongside Board Migrator. See the
[manual setup and maintenance guide](docs/installation_guide.md) for details.

## Start a demonstration

Invoke the `fpoc` skill by name in Vero Coder, `/fpoc` in GitHub Copilot or Claude Code,
or `$fpoc` in Codex.

> Use my FRDM-MCXN947 with cm33_core0 and the SDK in /path/to/mcuxsdk.
> Show a startup greeting on the debug UART. Verify the greeting after each reset.

The agent drafts [fpoc_config.json](skills/fpoc/references/fpoc_config.example.json) from the
request. Supply the board revision, wiring, documents and external hardware when available.
You review the target, test criteria and implementation plan before firmware work.

In Phase 0 the agent asks which documents should guide the design. Supply local files or
folders such as customer specifications, MCU manuals, schematics, application notes or coding
guidelines, or confirm you have no extra documents. The agent indexes the approved sources,
checks the findings during feasibility analysis and shows how each finding affects a feature
or test before you approve the plan. Review the cited pages and decisions for accuracy.
See [document collection](skills/fpoc/references/inputs.md) for formats and configuration.

## FPOC workflow

```mermaid
flowchart TD
    A[FAE requirement] --> B[Check environment and SDK]
    B --> B0[Ask for planning documents or confirm none]
    B0 --> C[Confirm board, MCU, core, documents and test criteria with the FAE]
    C -->|Configuration approved| E[Review indexed sources, hardware and wiring]
    E --> D{Feasible?}
    D -->|No| R[Resolve blockers with the FAE]
    R --> A
    D -->|Yes, with mitigations if needed| F[Select a compatible SDK example]
    F --> G[Draft implementation plan with cited design decisions]
    G --> H{FAE approves plan?}
    H -->|Modify| G
    H -->|Approve| I[Create and build standalone baseline]
    I --> J[Configure and validate pins and clocks]
    J --> K[Implement firmware]
    K --> L[Build and run firmware checks]
    L -->|Build errors| K
    L -->|Passed| T{Hardware ready and access authorized?}
    T -->|Yes| M[Flash and debug on the board]
    M -->|Runtime errors| K
    M --> N[Validate each requirement against test evidence]
    T -->|No| U[Record pending tests and reasons]
    N -->|Failed tests| K
    N -->|Tests outstanding| U
    N -->|All verified| V[FAE signs off on results]
    U --> W[FAE acknowledges pending tests]
    V --> O[Hand off FPOC, README and demo instructions]
    W --> O
    O --> P[Save reusable lessons if memory is enabled]

    style A fill:#c5e3fa,stroke:#2874a6,color:#111
    style H fill:#ffedb3,stroke:#c99a00,color:#111
    style O fill:#c8efcf,stroke:#278643,color:#111
```

## Project files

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
    document_decisions.md        cited decisions when planning documents are supplied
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
