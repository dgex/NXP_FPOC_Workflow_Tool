# Phase 4 — Implementation review

Write output/fpoc_manifest.json using the schema. Copy target and application_plan verbatim into
target and application. Use one pin_map row per pin with the exact peripheral name used in pin_info.
Use clock_map target IDs from Config Tools output, for example System_clock when present.
Write output/fpoc_plan.md covering the architecture, test milestones, SDK baseline, wiring, conflicts,
capability gaps, memory, clock tree and assumptions. Present it alongside the guidelines and any
unverified facts. Resolve material uncertainty. Record explicit approval with --approval approved.

Plan [Phase 6.5](phase_6_5.md) before approval. Include the proposed register checks,
their sources and the post-initialization breakpoint in the review. If safe checks cannot
be established, document the gap and plan for pending bring-up.
