# fpoc-runtime-debug - troubleshooting (cannot start GDB / cannot halt)

Moved out of SKILL.md to keep the skill text short. SKILL.md keeps the heading and a summary.
Script paths are relative to this skill's directory (see SKILL.md).

Every symptom below traces back to the halt discipline at the top; the fix is to apply it, not to
retry the same call.

| Symptom | Root cause | Fix |
|---------|-----------|-----|
| `reset`/`resume`/`continue` "succeeds" but nothing happens | GDB server is a SYNCHRONOUS remote and rejects commands while the core RUNS, discarding the failure | `halt` (or `reset halt:true`), CONFIRM stopped (`read_register PC`), then reissue |
| Cannot halt / memory+register reads come back empty | Same - the core was running, or the server never actually acquired the probe | Verify ownership after `start_debug_session` (`gdb_server_status` + a `device_info` register read); `gdb_server_stop` + retry ONCE |
| `start_debug_session` reports running but later calls fail | Startup returned on the spawn before it got the probe (it can even have already exited) | Confirm with `gdb_server_status` AND a register read before proceeding; retry once |
| Target halts/faults immediately or is unbootable | Breakpoint comparators left ARMED by a previous session survive reset | `clear_breakpoints` at session start (already step 3 of the discipline) |
| Session will not start; probe "busy"/not found | Probe held by a stale GDB server or the VSCode debugger, or wrong probe software | `check_setup` first; stop the other holder / close the VSCode debug session |
| `set_device` fails like broken hardware | Wrong/guessed device name | `search_devices` / `list_devices`, set the EXACT string |
| "No target device configured" or "No SVD configured" after it was set | The jlink MCP server restarted and lost its runtime settings (seen on the FRDM-MCXN947 run) | Repeat `set_device` and `set_svd_path`, then repeat the call |
