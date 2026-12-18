# Phase 0 — Preflight and configuration

Read references/inputs.md and follow its document collection step before drafting or approving
the configuration. Ask for supporting files or folders, or an explicit choice to proceed without
extra documents. Show the proposed source list alongside the requirements for approval.
Run python "$F" probe. Distinguish optional IDE and debug integrations
from build prerequisites. Use fpoc-installer for missing tools with consent. Check SDK registration
via config sdk-check --config fpoc_config.json and MCUXpresso listRepositories where available.
Review the complete configuration with the user, including revision, core, peripherals, external
hardware, SDK location and measurable acceptance criteria. After Continue and configuration approval
run workflow start --accept-notice and workflow advance 0 --approval approved. This checks the build
environment, indexes the SDK and supplied documents, checks board/core and writes
output/analysis/feature_inventory.json and output/analysis/planning_documents.json.
Check the latter for missing sources and OCR warnings before Phase 1.
Use workflow status on a resumed run. Never restart an existing journal.
