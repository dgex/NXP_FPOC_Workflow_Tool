# Phase 1 — Hardware inventory

Read feature_inventory.json. Use inputs tables build for configured target_bom and target_netlist
data, inputs sdk board BOARD --core CORE and targeted searches for primary evidence.
Write output/analysis/hardware_inventory.json using its schema, including each additional_hardware
name. Write output/analysis/net_pin_map.json using net_pin_map.schema.json with a connections array of net, connector, pin,
voltage, evidence, reliability and citations where available. Record jumper and population doubts.
Review unverified_facts.md if produced. Resolve uncertain wiring before using it on hardware.

Read output/analysis/planning_documents.json. Phase 0 has already indexed these documents.
For each distinct content ID, inspect relevant sections using inputs search and inputs page
--doc ID --page N. Review diagrams visually and check partial_text or needs_ocr pages against
the original. Request readable evidence if needed. Never invent a finding from unreadable text.
With documents, write output/analysis/document_review.json per document_review.schema.json.
Record every material constraint separately using unique IDs, the inventory doc ID and
one-based indexed page. For example, a review could contain the following finding.

```json
[{"id":"D1","doc":"0123456789abcdef","page":2,"finding":"The greeting must use the debug UART after reset."}]
```

For an irrelevant document, cite its scope and explain why it has no effect on the demo.
If an older run lacks an inventory, reopen Phase 0 to add documents. Skip the review for
an empty inventory.
