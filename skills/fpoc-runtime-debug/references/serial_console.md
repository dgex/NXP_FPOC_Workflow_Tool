# fpoc-runtime-debug - serial console (step 1.5)

Moved out of SKILL.md to keep the skill text short. SKILL.md keeps the heading and a summary.
Script paths are relative to this skill's directory (see SKILL.md).

MOST NXP SDK examples route `PRINTF` over the onboard debug-probe VIRTUAL COM port (J-Link OB /
MCU-Link / LPC-Link2), NOT RTT. Capture it so you can correlate the last log line before a fault
with the gdb/`diagnose_crash` output. A board often enumerates MULTIPLE VCOMs and you cannot tell
up front which carries the log, so MONITOR ALL candidate ports at once. Discover ports and baud -
do NOT hardcode:

- Ports: `python scripts/serial_console.py list` enumerates ports and tags the
  debug-probe VCOMs (by USB descriptor: SEGGER / MCU-Link / LPC-Link / CMSIS-DAP).
- Baud: pass `--source-dir <example/build dir>` and the helper auto-detects the console baud from
  the firmware source/board config; it warns and falls back to 115200 if none is found. `--baud <n>`
  always overrides.
- Capture is a PRODUCER / CONSUMER split. Run the PRODUCER ONCE for the WHOLE milestone: it opens
  the port(s) and continuously APPENDS every line to an append-only buffer file
  (`<debug>/serial_console.log`) that is NEVER truncated - so nothing is ever lost to a clear/reopen
  race. You (the CONSUMER) never open the port; you only run short `read` / `wait` commands that
  return new lines from that buffer via a saved cursor. All subcommands share `--dir <debug dir>`.
  The `produce` verb SELF-DETACHES (OS-correct, redirecting the child's own output to
  `<debug>/serial_stdout.log` and writing its PID to `<debug>/serial.pid`), prints the PID, and
  returns immediately - so you run ONE ordinary foreground command (no `setsid`/`nohup`/`start`, no
  `&`, no PID hunt). With NO `--port` it monitors ALL detected probe VCOMs concurrently.
  - bash (macOS / Linux):
    `python scripts/serial_console.py produce --dir ./output/debug \
     --source-dir <example/build dir> --per-port-logs --seconds 1200 --max-idle 300`
  - Windows (cmd):
    `python scripts\serial_console.py produce --dir .\output\debug ^

     --source-dir <example/build dir> --per-port-logs --seconds 1200 --max-idle 300`
  `--per-port-logs` also writes a per-port buffer; `--all-ports` widens to every serial port; repeat
  `--port` to restrict to a known subset. Needs `pyserial` (`pip install pyserial`) - announce the
  install if missing.

- CONFIRM READY BEFORE YOU RESET (avoids the startup race), in its OWN command. The producer needs a
  moment to open the port(s); check its status and only flash/`reset`/`resume` once ports are open:
  `python scripts/serial_console.py status --dir ./output/debug`
  prints JSON with `opened` (the ports actually open), `pid_alive`, and `idle_seconds`. Poll it a few

  times (0.5s apart) until `opened` is non-empty, THEN proceed. `status` also lets you later tell a
  SILENT board (`pid_alive:true`, `idle_seconds` high) from a DEAD producer (`pid_alive:false`).

Log source: UART/VCOM serial is the console channel here (RTT is deferred). Each line is
`[PORT]`-tagged, so once you see which port carries `PRINTF` you can focus there. If no VCOM
enumerates, note it and rely on gdb / `diagnose_crash` state alone. Only ever consume via
`read`/`wait` (which read the buffer FILE) - never open the port yourself, or you fight the producer
for it and miss lines.
