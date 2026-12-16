# Phase 5 — Standalone baseline

Read build_tooling.md. Import the selected example as a Freestanding project at output/DEMO_NAME
using MCUXpresso importExampleFromRepo. With no MCP use the example CMakeLists.txt, Kconfig,
prj.conf, example.yml and board files as a template for a local project. For a supported hello_world
layout run python /absolute/path/to/fpoc/scripts/scaffold_console.py from the workspace.
Keep SdkRootDirPath absolute. Configure CMakePresets.json and mcux_include.json with a debug
configure/build preset using Ninja, armgcc, board, core_id and CMAKE_EXPORT_COMPILE_COMMANDS=ON.
Use debug/ for the build directory. The phase check compiles the baseline and validates CMakeCache.
Keep a pristine file list and preserve the SDK notices.
