# mcu-runtime-debug - probe backends (J-Link, OpenOCD, Black Magic)

Moved out of SKILL.md to keep the skill text short.

The jlink MCP server is MULTI-BACKEND, so you use it EXCLUSIVELY for every probe - there is no
hand-driven CLI debug path. The backend is selected by the `PROBE_TYPE` env var when the server is
launched (you do not switch it at runtime):

- `PROBE_TYPE=jlink` (DEFAULT) - SEGGER J-Link / J-Link OB / J-Link EDU. Set `JLINK_DEVICE`.
- `PROBE_TYPE=openocd` - ST-Link, CMSIS-DAP, FTDI, or J-Link via OpenOCD. Set `OPENOCD_INTERFACE`
  (e.g. `interface/stlink.cfg`) and `OPENOCD_TARGET` (e.g. `target/stm32f4x.cfg`).
- `PROBE_TYPE=blackmagic` - Black Magic Probe. Set `BMP_SERIAL_PORT`.

All 31 control/flash/fault tools (`set_device`, `flash`, `halt`, `reset`, `read_memory`,
`diagnose_crash`, `snapshot`, `gdb_*`, ...) work IDENTICALLY across backends, so this skill's loop is
backend-agnostic. WHEN NO J-LINK IS PRESENT: do NOT drop to a CLI runner - point the server at
`PROBE_TYPE=openocd` (or `blackmagic`) for the attached probe and keep using the same MCP tools.

> RTT IS DEFERRED (J-Link-only). RTT is not part of the current default flow, and the OpenOCD /
> Black Magic backends do not support it at all. The debug console is captured over UART/VCOM SERIAL
> for EVERY backend (step 1.5). The `rtt_*` tools are intentionally omitted from this skill's loop;
> a user may re-enable RTT later on a J-Link backend, but it is not assumed here.
