# Phase 6.5 — Hardware bring-up and register verification

## Plan during Phase 4

Add a top-level `register_checks` array to `output/fpoc_manifest.json` for live checks.
Cover every pin_map.to_pin and clock_map.target.id. Use the exact device and core's
reference manual, SDK headers and SVD. Derive expected bits from the approved mux,
clock source, dividers, gates and lock state as applicable. Use multiple checks per
target when needed. Include only stable fields safe to read while halted. Exclude
write-only, read-to-clear and other side-effect registers. Never guess missing fields.

Illustrative entries only, with fictional names and decimal bit patterns:

```json
[
  {"kind":"pin","id":"P0","register":"PORT.MUX0","mask":112,"expected":32,"source":"Example mux table"},
  {"kind":"clock","id":"Core","register":"CLK.SEL","mask":3,"expected":1,"source":"Example clock table"}
]
```

## Capture after Phase 6

1. Confirm the physical target, core, probe, wiring and explicit permission to flash,
   run and halt the baseline. Plan approval alone does not authorize hardware access.
2. Follow fpoc-runtime-debug to load the Phase 6 image and stop after board initialization.
   Confirm the breakpoint and halted core. Use the exact SVD or SDK addresses to read
   only the approved registers through the debugger. Preserve the raw transcript under
   output/debug/. Resume or disconnect as agreed with the FAE.
3. Write `output/debug/bringup.json` using the manifest target verbatim, actual probe,
   breakpoint, SHA-256 of the flashed build artifact and unsigned decimal register words.
   Example structure (replace every example value with observed data):

```json
{
  "status":"captured",
  "target":{"board":"example","core":"single"},
  "probe":"probe identifier",
  "breakpoint":"main.c:42",
  "sha256":"replace with image digest",
  "readings":{"PORT.MUX0":160,"CLK.SEL":1}
}
```

Show the FAE the raw evidence and comparisons. After confirmation run
`python "$F" workflow advance 6.5 --approval approved`. The CLI checks image identity
and compares each (reading & mask) with expected. A mismatch blocks advancement.
Correct the cause and recapture. Reopen 6 for configuration changes or 4 for plan
changes. Never relabel a mismatch as pending.

## Unavailable hardware or incomplete access

If hardware, authorization, tooling or safe register definitions are unavailable,
record the specific reason in the same file, for example
`{"status":"pending","reason":"Board unavailable"}`. Only after explicit FAE
acknowledgement run `python "$F" workflow advance 6.5 --approval pending-acknowledged`.
Report bring-up separately at handoff. Register evidence describes the baseline only.
Always repeat relevant checks after firmware changes and complete functional acceptance.
