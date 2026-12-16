# Phase 0 — Preflight and configuration

Read references/inputs.md. Run python "$F" probe. Distinguish optional IDE and debug integrations
from build prerequisites. Use fpoc-installer for missing tools with consent. Check SDK registration
via config sdk-check --config fpoc_config.json and MCUXpresso listRepositories where available.
Review the complete configuration with the user, including revision, core, peripherals, external
hardware, SDK location and measurable acceptance criteria. After Continue and configuration approval
run workflow start --accept-notice and workflow advance 0 --approval approved. This checks the build
environment, indexes the SDK, checks board/core and writes analysis/feature_inventory.json.
Use workflow status on a resumed run. Never restart an existing journal.
