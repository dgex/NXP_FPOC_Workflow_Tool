# FPOC 1.0.0 release

The package contains the seven sibling skills, host installer, guides, NXP license and AI addendum,
original SPDX document, adapted SPDX inventory and SHA256SUMS. Board SDKs, device family packs,
toolchains, local configurations, captured data and firmware are excluded.

From a clean repository checkout, run the regression suite below and build the release ZIP.

```sh
python tools/package.py
cd dist
sha256sum -c NXP_FPOC_Workflow_Tool-1.0.0.zip.sha256
```

After extracting the archive, change to its root and run `sha256sum -c SHA256SUMS`.
Follow INSTALL.md to set up the selected host.
Host installation tests use isolated directories. They do not exercise live IDE integrations.
The board-specific hardware procedure is in hardware_pilot.md.

The package can also be built from the repository's Actions tab using the manual
“Build FPOC release” workflow. Download the artifact and extract the outer GitHub wrapper
to retrieve the ZIP and its checksum. The workflow creates no GitHub release or tag.

## Repeatable SDK regression tests

From the repository root, activate the SDK Python environment with Arm GCC, CMake and Ninja
on PATH and ARMGCC_DIR set. The default suite skips the two physical-target builds unless
FPOC_TEST_SDK points to the extracted SDK.

```sh
FPOC_TEST_SDK=/path/to/mcuxsdk python -m unittest discover -s tests -v
```

The SDK 26.09.00 fixtures build hello_world for frdmmcxn947 cm33_core0 and evkbmimxrt1170 cm7.
They exercise every phase, compare the compiled pins and clocks to fixed expectations, and check
that source edits invalidate completion. Temporary test workspaces use simulated review decisions.
No probe is opened and runtime validation remains pending. Investigate differences in other SDK
releases before changing the expected pin or clock values.
