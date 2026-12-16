# Phase 1 — Hardware inventory

Read feature_inventory.json and index the supplied documents with inputs build --role target_docs
target_board_docs. Index requirements and each module too. Use inputs tables build for BOM/netlist
data, inputs sdk board BOARD --core CORE and targeted searches for primary evidence.
Write output/analysis/hardware_inventory.json using its schema, including each additional_hardware
name. Write output/analysis/net_pin_map.json using net_pin_map.schema.json with a connections array of net, connector, pin,
voltage, evidence, reliability and citations where available. Record jumper and population doubts.
Review unverified_facts.md if produced. Resolve uncertain wiring before using it on hardware.
