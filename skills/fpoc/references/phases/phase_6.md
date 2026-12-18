# Phase 6 — Pins and clocks

Follow fpoc-pin-clock-config with TARGET_IS_EVK=1 for both EVK and FRDM. Use validated SDK configuration
when it exactly implements the approved wiring. Otherwise generate project-local files using Config
Tools and update CMake. Write output/pin_info.json as an array of ip and pins entries following the
sibling skill. Include debug pins. Inspect warnings. The check rebuilds, finds the actual compiled
pin_mux.c and clock_config.c and runs both validators against the approved manifest.
Reopen phase 4 for a changed assignment. Never edit shared SDK files.
