# fpoc-runtime-debug - interactive VSCode MCUXpresso debug (step 4)

Moved out of SKILL.md to keep the skill text short.

The VSCode MCUXpresso extension generates a debug launch from the same `runners.yaml`, so the user
can open the project and press Debug to step interactively. Optionally author a `.vscode/launch.json`
(cortex-debug or the MCUXpresso launch type) pointing at the `.elf` and the matching probe runner.
Document both the automated loop and the GUI path. NOTE: the VSCode debugger and this skill's GDB
server both want the probe - only one can own it at a time, so tear down one before starting the
other (a leftover holder is a common "cannot start" cause).
