---
name: fpoc-application-planner
description: Select a board-supported MCUXpresso example and design an implementation and acceptance test for each industrial MCU demonstration requirement.
---

Read fpoc_config.json, output/analysis/ and output/feasibility.md. For each requested peripheral,
search the indexed SDK with python "$F" inputs sdk example --board BOARD --find WORDS.
Confirm exact board and core support in example.yml, the board-specific configuration, linker
and pin files. Inspect shared resources across candidate examples, particularly DMA channels,
interrupt priorities, transceivers, oscillator roots, RTOS ownership, RAM, cache and startup.
Choose one bootable baseline. Record why it fits and which compatible drivers to add.
Use additional examples as implementation references. Avoid importing duplicate startup or main code.

Write output/application_plan.json to references/application_plan.schema.json.
Use the indexed path for baseline, for example examples/demo_apps/hello_world. List every feature
ID once, its SDK component, project file and implementation approach, and a measurable test.
Raise unavailable functionality before implementation. Never silently reduce an acceptance criterion.

When the approved planning inventory contains documents, read output/analysis/document_review.json
and the cited pages before choosing a baseline. Apply each finding to the affected features
and tests. Record the rationale in each feature's document_decisions map keyed by finding ID,
including reasons for any no-change decisions. Follow the Phase 3 instructions in fpoc.
