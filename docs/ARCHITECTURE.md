# Architecture

The agent reads [fpoc](../skills/fpoc/SKILL.md) and the current phase file. It interprets
requirements, reviews evidence, authors firmware and conducts the demonstration. The command
line tools perform repeatable checks. They do not generate arbitrary applications unattended.

| Skill | Responsibility |
|---|---|
| fpoc | Configuration, indexing, phase checks, build and acceptance |
| fpoc-installer | Dependency discovery and consent-based setup |
| fpoc-feasibility-assessor | Resource, package, routing and electrical constraints |
| fpoc-application-planner | SDK example selection and per-feature implementation |
| fpoc-pin-clock-config | Config Tools generation and pin and clock checks |
| fpoc-runtime-debug | Probe, serial capture and bounded debugging |
| fpoc-cortex-m-debug | Cortex-M fault decoding |

The [phase sequence](../skills/fpoc/references/phases.md) preserves the original numbering.
The configuration is the authority for the feature IDs and observable criteria. The application
plan maps every ID to components, implementation and tests. Approval binds the target and plan.
The validation matrix must cover the same IDs exactly. A user reviews whether evidence actually
supports the requested behavior. The CLI checks files and recorded decisions, not physical truth.

The SDK index is structural. The journal uses a lightweight SDK fingerprint. Changes to
dependencies without a version change may require reindexing and a clean rebuild.
