# Phase 4 — Implementation review

Write output/fpoc_manifest.json using the schema. Copy target and application_plan verbatim into
target and application. Use one pin_map row per pin with the exact peripheral name used in pin_info.
Use clock_map target IDs from Config Tools output, for example System_clock when present.
Write output/fpoc_plan.md covering the architecture, test milestones, SDK baseline, wiring, conflicts,
capability gaps, memory, clock tree and assumptions. Present it alongside the guidelines and any
unverified facts. Resolve material uncertainty. Record explicit approval with --approval approved.

When the current inventory has documents, include output/document_decisions.md verbatim
in fpoc_plan.md under a document review heading. Show the FAE each source, page, finding,
affected feature and decision before seeking approval. Check the design and tests against
the actual cited content. Reopen the earliest affected phase to correct discrepancies.
