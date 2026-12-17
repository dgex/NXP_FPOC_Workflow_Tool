# Setup and maintenance

For the agent-assisted path, use the [quick install](../README.md#quick-install).
For manual installation extract the ZIP, read the [license](../LICENSE.txt) and
[AI addendum](../LICENSE_ADDENDUM.txt), then open a terminal in the extracted folder.

Use Python 3.10+ with venv and pip or an available uv installation. Substitute python3
or py -3 if needed. The examples use Vero Coder. For GitHub Copilot, Codex or
Claude Code replace `vero` with `copilot`, `codex` or `claude` respectively.

```sh
python install.py vero --plan
python install.py vero --setup
python install.py vero --check
```

The plan reports changes without installing anything. Setup uses uv when available,
otherwise venv and pip. It installs jsonschema, pypdf, openpyxl and pyserial privately.
Add `--build-tools` to setup to install missing CMake and Ninja privately as well.
Packages require an accessible package index or populated cache. No global PATH edits
are made. Pass `vero` explicitly for Vero Coder. Automatic session detection only covers
Copilot, Codex and Claude Code.

| Host | Default skills directory |
| --- | --- |
| Vero Coder | ~/.vero/skills |
| GitHub Copilot | ~/.copilot/skills |
| Codex | ~/.agents/skills |
| Claude Code | ~/.claude/skills |

On Windows, Vero uses `%USERPROFILE%\.vero\skills`. After setup, reload VS Code
and ask Vero Coder to list its available FPOC skills. The installer checks files and
imports. Only the running agent can confirm discovery.

Use `--destination PATH` consistently for a custom location. The seven skills sit beside
a hidden .fpoc directory containing the private environment and file hashes. Setup adopts
identical copies, rejects differing unmanaged files and leaves Board Migrator untouched.
If upgrading from a skills-only release, move any conflicting FPOC folders to a backup
outside the host directory after reviewing them. Keep shared Board Migrator folders.

## Verify the build environment

From the installed skills directory run these commands.

```sh
python fpoc/scripts/runtime.py --discover
python fpoc/scripts/runtime.py fpoc/scripts/fpoc.py env
```

The launcher sets paths only for the child process. Use it for each Python command in
the [walkthrough](getting_started.md), passing the skill-relative script path first.
For firmware builds use Arm GNU, CMake with preset version 4 support and Ninja.
Set ARMGCC_DIR to the toolchain root if discovery is ambiguous. Set FPOC_SDK to an
extracted MCUXpresso SDK or its west workspace to suggest a location. Select the SDK,
board and core per demonstration. Install SDK-specific Python dependencies into .fpoc/env
when required by that SDK. A successful tool check does not verify a firmware build.

See the [platform guide](../skills/fpoc-installer/references/install_guide.md) for Windows
tool installation and other platform download links. Config Tools supports new pin and clock
generation. Hardware verification requires a suitable probe and authorized access.

## Maintain an installation

Run commands from an extracted release using the same host and destination.

- **Update or repair** using --plan and --setup again. Missing files are restored.
  Changed or additional user files stop replacement. Review them before retrying.
- **Check** using --check with the matching release. This compares skill files and
  verifies imports for managed installations.
- **Uninstall** using `python install.py vero --uninstall`. This moves managed skills and
  the private environment outside the skills directory. The printed recovery folder
  remains on disk for review. Projects, SDKs and shared tools stay in place.
- **Skills only** using `python install.py vero` for an existing Python environment.
  Install both requirements files from skills/fpoc/scripts and skills/fpoc-runtime-debug/scripts
  in that environment. This mode does not create a managed uninstall record.
