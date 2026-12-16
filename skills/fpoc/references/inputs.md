# Inputs

Use fpoc_config.example.json and fpoc_config.schema.json. Draft the configuration in the workspace
with config draft --board BOARD --core CORE --demo-name NAME --sdk PATH --feature ID DESCRIPTION ACCEPTANCE.
Repeat --feature as needed. Review fpoc_config.draft.json then config write. Existing files are
preserved. Use config find for an existing configuration. Paths are relative to the workspace.
Use exact SDK board folder names. For a board with no core subdirectories use single and verify
the actual MCU core separately. Inspect examples/_boards before proposing a value.
Use inputs.target_docs, inputs.target_netlist, inputs.target_bom, inputs.requirements and
additional_hardware for external modules and documentation. No existing firmware is needed.
