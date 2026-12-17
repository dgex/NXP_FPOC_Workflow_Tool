# Install NXP FPOC from the release ZIP

For an agent handling an installation request, follow these steps in the current conversation.
No project, board, SDK selection or host restart is needed to run setup.

1. Locate the requested NXP_FPOC_Workflow_Tool ZIP. If several releases match and the intended
   version is unclear, ask which to use. Extract to a fresh temporary directory. Work from the
   directory containing this file and install.py. Read LICENSE.txt and LICENSE_ADDENDUM.txt.
   Verify the archive against its standalone SHA-256 if available. Stop on a mismatch.
2. Pass the requested host explicitly as HOST. Otherwise use the agent running this
   conversation. In Vero Coder use `vero` and label the approval “Install for Vero Coder”.
   In GitHub Copilot use `copilot`. Codex uses `codex` and Claude Code uses `claude`.
   If unclear, offer Vero Coder and GitHub Copilot first, followed by Codex and Claude Code.
   Do not infer the active agent from installed VS Code extensions or existing folders.
   Find Python 3.10+ using python, python3 or py -3. If unavailable, help the user
   install Python from python.org and resume. Use the working interpreter throughout.
3. Run `python install.py HOST --plan`. Run `python -B skills/fpoc-installer/scripts/installer.py probe`
   for integration hints (exit 31 means missing items). Check MCUXpresso listToolchains and
   listRepositories if available. Reuse existing tools. Missing optional integrations are fine.
   Do not access hardware. Never overwrite a conflict or remove older skills by name.
4. Show one short plan covering the target folder, seven skills, private environment, Python
   packages, any updates, and missing build tools. Include --build-tools when CMake or Ninja
   is missing and the user wants to compile. Offer the relevant Windows Arm GCC steps from
   skills/fpoc-installer/references/install_guide.md in the same plan. On Linux and macOS
   give the Arm GNU download link if needed. Defer debug software, Config Tools, extensions
   and sign-ins until requested. Obtain one approval for the proposed changes.
5. Run `python install.py HOST --setup` with any approved --build-tools option. Run approved
   platform steps inline from the guide. Use the existing approval for the listed changes.
   Leave administrator prompts and account sign-in to the user. Never install globally with pip.
6. Run `python install.py HOST --check`. From the printed skills directory run
   `python fpoc/scripts/runtime.py fpoc/scripts/fpoc.py env`. Report skill readiness and
   build prerequisites separately. A missing compiler can wait until the first firmware build.
   Report SDK candidates without selecting a board. An actual build verifies SDK compatibility.
7. If skill discovery needs refreshing, restart the host once after setup. Open a dedicated
   demo folder and invoke the `fpoc` skill by name in Vero Coder, `/fpoc` in GitHub Copilot or Claude Code,
   or `$fpoc` in Codex.
   For an update or repair repeat the same steps. For a requested uninstall see
   [the maintenance instructions](docs/installation_guide.md).
