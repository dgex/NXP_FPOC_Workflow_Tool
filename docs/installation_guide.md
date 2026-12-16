# Local installation

Read the [license](../LICENSE.txt) and [AI addendum](../LICENSE_ADDENDUM.txt). Keep the seven folders
under skills together. For a local trial, point the agent to the absolute path of fpoc/SKILL.md.
For discovery, copy the seven sibling folders into the host's user skill directory and restart the host.
Use `~/.agents/skills` for Codex, `~/.claude/skills` for Claude Code or `~/.copilot/skills` for Copilot.
Check for existing folders before copying. Keep local customizations and review any name collisions.

From the extracted package or repository, run the command for your host.

```sh
python install.py codex
python install.py claude
python install.py copilot
```

Use `python install.py codex --check` to verify a copy. Replace codex with the selected host.
The installer leaves differing folders untouched. Use `--destination PATH` for a custom skills
directory. Restart the host after installation. The installer copies skills only.

From the repository root, use a Python virtual environment with your MCUXpresso SDK dependencies.
Install the additional packages and run the tool checks.

```sh
python -m pip install -r skills/fpoc/scripts/requirements.txt -r skills/mcu-runtime-debug/scripts/requirements.txt
python skills/fpoc/scripts/fpoc.py probe
python skills/fpoc/scripts/fpoc.py env
```

Use Python 3.10 or newer, CMake with preset support, Ninja and Arm GNU tools on PATH.
Set ARMGCC_DIR to the toolchain root. Use an extracted MCUXpresso SDK with examples/_boards
and devices, or its parent west workspace. Check the installed board ID and core.
The [installer skill](../skills/fpoc-installer/SKILL.md) contains Windows setup and
[tool-specific instructions](../skills/fpoc-installer/references/install_guide.md).

MCUXpresso for VS Code supports project import. ChipDocs supports part checks.
Config Tools and the device dataset are needed for new pin or clock generation.
Runtime verification needs a compatible probe and authorized board access.
The standalone console scaffold uses CMake preset version 4 and the SDK's example layout.
