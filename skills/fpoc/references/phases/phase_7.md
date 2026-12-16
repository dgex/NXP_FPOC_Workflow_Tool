# Phase 7 — Firmware and runtime

Implement the plan incrementally. Build each milestone using python "$F" build output/DEMO_NAME
debug --fpoc-config fpoc_config.json. Record memory usage, compiler diagnostics, unresolved risks
and observations in output/implementation_log.md. Resolve deviations with the FAE. Run a clean
final build when source, SDK or build flags change. The phase check rebuilds, verifies board files,
scans stubs and warnings and checks compile registration. Review every finding.
After confirming the physical target, connections and authorization, use fpoc-runtime-debug and
fpoc-cortex-m-debug for flash, UART capture and fault isolation. Respect the debug budget. Test the full
application after all milestones. Store real evidence under output/debug/. Record missing hardware
or authorization as pending. Repeat affected tests after any firmware change.

For an approved FRDM-MCXN947 or RT1170 EVKB greeting pilot, see docs/hardware_pilot.md
in the distribution. The optional console_pilot.py script in fpoc-runtime-debug/scripts
selects the debug UART by exact MCU-Link serial. Use --capture-only for a reset observation.
