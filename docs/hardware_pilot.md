# Console pilot on MCU-Link

Use this optional procedure in phase 7 with a dedicated board and explicit permission to replace
its application. It exercises flash boot, UART transmit and receive. It does not test CAN, Ethernet,
displays, I2C or application timing. Keep all logs and previous firmware outside Git.

| SDK board | Core | SDK build type | Flash |
|---|---|---|---|
| frdmmcxn947 | cm33_core0 | debug | MCXN947VDF internal flash |
| evkbmimxrt1170 | cm7 | flexspi_nor_debug | RT1170 B, 64 MiB QuadSPI, 4 KiB sectors |

1. Use SDK 26.09.00 and the approved hello_world baseline. Keep the SDK greeting and character
   echo loop. In the local hello_world.c replace the literal `hello world.` with
   `FPOC frdmmcxn947 hello world.` or `FPOC evkbmimxrt1170 hello world.` as appropriate.
   Build and review the ELF addresses. Use the console scaffold's debug preset for both.
2. Install pyOCD 0.47.0, pyserial and pyelftools in the pilot Python environment.
   Keep arm-none-eabi-objcopy on PATH. For MCXN947 obtain the matching NXP MCXN947_DFP pack.
   For RT1170 use the SDK root with devices/ and its 64 MiB QuadSPI FLM.
3. Use `python -m pyocd list` and `python -m serial.tools.list_ports -v`. Physically confirm
   the selected board and full probe serial. Check device permissions. Disconnect any serial terminal.
   Set PILOT to the absolute path of skills/fpoc-runtime-debug/scripts/console_pilot.py.
4. Run only the command for the confirmed target after authorization. Replace SERIAL and paths.

```sh
python "$PILOT" frdmmcxn947 --uid SERIAL --pack /path/to/NXP.MCXN947_DFP.26.09.00.pack \
  --image output/console/debug/hello_world_cm33_core0.elf --output output/debug/frdm.json --flash
python "$PILOT" evkbmimxrt1170 --uid SERIAL --sdk /path/to/mcuxsdk \
  --image output/console/debug/hello_world_cm7.elf --output output/debug/evkb.json --flash
```

The RT1170 adapter checks the M7 and chip ID, backs up affected sectors beside the evidence file,
uses the SDK flash algorithm, and compares the bytes against the local binary. It requires an
existing matching flash layout. The FRDM uses pyOCD sector programming without a backup.
On an interrupted write preserve the backup and investigate before retrying. Do not mass erase.
Press the physical RESET button when prompted. For an already programmed board use
`--capture-only` in place of `--flash` and a fresh output path. This associates a local ELF hash
with an observation but cannot establish flash contents on its own.

The test opens the matching UART at 115200 8N1, checks the selected board's greeting and requires
the board to echo a random challenge. Review the capture before recording pass or fail in phase 7.5.

## Pilot coverage

On the connected FRDM-MCXN947 the internal flash pilot printed its board-specific greeting and
echoed a random challenge after programming. On the RT1170 EVKB the M7 adapter verified the
32,380-byte FlexSPI binary by readback. Probe reset left the M7 in ROM. Launching the verified
image at its SDK Reset_Handler with the debugger produced the expected board greeting and a
matching echo. Record debugger launch and autonomous reset as separate observations.
The console check covers this SDK application only. A UART echo does not establish cold boot.
