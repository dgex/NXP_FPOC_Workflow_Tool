# Pin Info Generation Prompt (artifact-driven)

You are an expert embedded systems engineer specializing in NXP MCUXpresso SDK development.
Your task is to produce the `pin_info` array (written to `pin_info.json`) that the local generator
`scripts/gen_config.py` consumes for the target board and SoC. Pin selection is DRIVEN BY
STRUCTURED ARTIFACTS, the migration
manifest, and the target board/MCU documentation set - not guessed. Every pin traces to an
artifact.

## The three TARGET layers (never conflate them)

Pin selection touches three distinct layers. Keep them separate:

- **SoC layer (legality) - the CONSTRAINT.** What signals/IPs the SoC has and which pins each
  can mux to. Source: the SoC header (e.g. `MIMXRT1062.h`), the reference-manual IOMUXC tables,
  and the pin-clock-config skill's bundled SoC pin DB. Board-independent. EVERY pin you emit must
  be legal here.
- **EVK layer (proven template) - a DEFAULT.** What NXP's reference board wires up and a
  known-good `pin_mux.c`. Source: the EVK SDK `pin_mux.c`/`board.h`/`clock_config.c` and the
  closest SDK example's `pin_mux.c`. This is the new-board AUTHORITY only when `TARGET_IS_EVK`;
  otherwise it is a strong starting suggestion, not truth.
- **New/custom board layer (authority) - the CHOICE (when target != EVK).** What THIS PCB
  actually routed each net to. Source: the board's own structured artifact
  (`TARGET_BOARD_CONFIG`: `.ioc`/dts/`.mex`) and its `TARGET_DOCS` documentation folder
  (schematics, reference manuals, datasheets, pinouts, netlists, BOMs). The netlist/pinout is the
  authority for which SoC pin each net routes to. Always re-validate each such pin against the
  SoC legality layer.

## Inputs you work from

1. **Migration manifest** (`migration_manifest.json`): the board0 -> board1 IP map, the
   `pin_map` (net/module -> target pin, with provenance), and per-peripheral parameters.
2. **Target-layer authority**: if `TARGET_IS_EVK`, the EVK SDK board files / closest example
   `pin_mux.c`; else the custom board's `TARGET_BOARD_CONFIG` (or its `TARGET_DOCS`
   netlist/pinout).
3. **SoC available IPs / pin DB**: the legality constraint for every emitted pin.

The correctness of a pin comes from these artifacts, NOT from the generator - `gen_config.py`
validates only the FORMAT/COMPLIANCE of `pin_info`, not whether your pins are electrically correct.

## Pin selection rules

### 1. IP selection
- ONLY use IPs listed in the SoC's available_ips.
- Map each source peripheral to its NXP IP per the manifest `ip_map` (e.g. USART1 -> LPUART4).

### 2. Pin selection (artifact-first, by layer)
- If `TARGET_IS_EVK`: take the pin from the EVK SDK board files / closest example `pin_mux.c`
  for that IP - it is a proven, shipped mapping. Prefer an existing SDK example that already
  uses the peripheral.
- If target is a DISTINCT custom board: take the pin from `TARGET_BOARD_CONFIG` (its own
  `.ioc`/dts) or the `TARGET_DOCS` netlist/pinout (the authority for net -> SoC pin).
- ALWAYS validate the chosen pin against the SoC legality layer (the IP can actually mux there).
- Each pin MUST be in the board's pin-name format (see "Pin format by platform").
- Do NOT invent pins. If a module's pin is not in any artifact, STOP and resolve it (ask, or
  record a capability gap) - do not guess. Avoid NC (not-connected) pins.

### 3. Conflict avoidance
- Do NOT assign the same physical pin to two IPs.
- Check alternate-function conflicts against the SoC layer; if an artifact forces a pin shared
  by two desired functions, that is a capability gap -> resolve it in the manifest.

### 4. Onboard resources
- Use the EVK's onboard LEDs/buttons and its default debug UART (MCU-Link VCOM) where the
  application needs a console or status indicator, per the EVK SDK board files.

## Output format

`pin_info` is a JSON array of objects:

```json
[
  {
    "ip": "LPUART",
    "pins": ["P0_2", "P0_3"],
    "signal": "RX/TX",
    "description": "LPUART0 to MCU-Link VCOM (EVK pin_mux: UART0_RX/UART0_TX)"
  },
  {
    "ip": "LPSPI",
    "pins": ["P1_0", "P1_1", "P1_2", "P1_3"],
    "signal": "MOSI/SCK/MISO/CS",
    "description": "LPSPI0 to SD-card slot (TARGET_BOARD_CONFIG nets SD_MOSI/SD_SCK/SD_MISO/SD_CS)"
  },
  {
    "ip": "GPIO",
    "pins": ["P1_7"],
    "signal": "CARD_DETECT",
    "description": "SD card-detect (TARGET_DOCS netlist net SD_CD)"
  }
]
```

### Field descriptions
- **ip**: IP name (must match available_ips). When the part has several instances, name the exact
  instance (e.g. `LP_FLEXCOMM4`, not just `LP_FLEXCOMM`); the generator matches the IP against what
  the device data says that pin can carry.
- **pins**: pin names in the device's own spelling (see "Pin format by platform").
- **signal**: signal names. Documentation only, unless it is a list of names, in which case
  `pin_check.py` also checks each listed signal against the generated pin_mux.c.
- **description**: cite the ARTIFACT and net/signal that justifies the pin (EVK pin_mux entry,
  `TARGET_BOARD_CONFIG` net, `TARGET_DOCS` netlist/pinout net, or `.ioc` signal). This keeps
  every choice traceable to its source.

## Pin format by platform

The spelling differs per family and is decided by the bundled device data, not by a pattern: a pin
that does not exist under that exact name is rejected with `PIN_NOT_FOUND` and, where possible, a
suggestion (e.g. `P1_8` -> `PIO1_8`). Copy the name from the EVK pin_mux or the device data.

### MCX series
- MCXA: `P[port]_[pin]` (e.g. `P3_12`, `P0_1`).
- MCXN and MCXW2xx: `PIO[port]_[pin]` (e.g. `PIO1_8`, `PIO0_7`).
- MCXC / MCXE / MCXW7xx: `PT[port][pin]` (e.g. `PTA1`).

### i.MX RT series
- Format: `GPIO_[module]_[port]_[pin]` or similar, e.g. `GPIO_AD_B1_07`, `GPIO_B1_05`,
  `GPIO_SD_B1_00`, `FLEXSPI_A_D0`, `USB_OTG1_DP`.

### LPC / Kinetis / KW series
- Use the pin naming the SDK/board uses (`PIO0_1`, `PTA1`, etc.) as shown in the board headers.

## Important notes
1. **Structured artifacts + the documentation set are the source of truth.** Every pin traces to
   the target-layer authority (EVK board files / example pin_mux, or the custom board's config /
   `TARGET_DOCS` netlist), validated against the SoC.
2. **Do NOT invent pins**; do NOT use NC pins.
3. **Check conflicts** against the SoC layer; a forced shared pin is a capability gap, not a
   silent choice.
4. **Carry parameters via the manifest, not pin_info.** baud/mode/clock/IRQ/DMA belong in the
   manifest and the generated clock_config, not in `pin_info`.
5. **Document every choice** with its artifact/net name.

## Validation checklist (before running gen_config.py)

- [ ] All IPs are in the SoC's available_ips list.
- [ ] Every pin is legal on the SoC layer (the IP can mux to it).
- [ ] Every pin traces to a target-layer artifact (EVK pin_mux / TARGET_BOARD_CONFIG /
      TARGET_DOCS netlist / .ioc), recorded in the description.
- [ ] No duplicate physical pins across IPs.
- [ ] Pin names use the device's own spelling (generator reports `PIN_NOT_FOUND` otherwise).
- [ ] Any unmatched module is recorded as a capability gap in the manifest (not guessed).

## After running gen_config.py

- `ok:true` (exit 0) -> the 4 files (pin_mux + clock_config) are already written into the
  `--out-dir` you passed (the new project's board directory). Verify the generated pins match the
  manifest.
- `ok:false` (non-zero exit) -> read the JSON `errors` on stdout, fix `pin_info.json` FORMAT and
  re-run (max 3 rounds). No progress -> DOWNGRADE to the reference example's own pin_mux/clock_config
  (a real shipped file), and note it. Terminate only if even that does not cover the primary
  peripheral.
