# FPOC 1.0.0 release candidate

The package contains the seven sibling skills, host installer, guides, NXP license and AI addendum,
original SPDX document, adapted SPDX inventory and SHA256SUMS. Board SDKs, device family packs,
toolchains, local configurations, captured data and firmware are excluded.

From a clean repository checkout run the SDK regression suite described in getting_started.md,
then run the packaging command.

```sh
python tools/package.py
cd dist
sha256sum -c NXP_FPOC_Workflow_Tool-1.0.0-rc.1.zip.sha256
```

After extracting the archive, change to its root and run `sha256sum -c SHA256SUMS`.
Use the installation guide to copy the skills into the selected host. The release is a candidate.
The build tests use the extracted SDK 26.09.00 with Arm GCC, CMake and Ninja on Linux.
Host installation tests use isolated directories. They do not exercise live IDE integrations.
The board-specific hardware procedure is in hardware_pilot.md.

The package can also be built from the repository's Actions tab using the manual
“Build FPOC candidate” workflow. Download the artifact and extract the outer GitHub wrapper
to retrieve the ZIP and its checksum. The workflow creates no GitHub release or tag.
