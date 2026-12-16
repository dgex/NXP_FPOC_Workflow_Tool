#!/bin/bash
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - Standardized project BUILD + VERIFY (Phase 7) (wrapper)
# =============================================================================
#
# Since Step 10 this file only finds a Python 3 and hands over to bm.py, the one
# implementation that runs on Windows, Linux and macOS:
#
#   python bm.py build <project-dir> [config]
#
# bm.py builds from INSIDE the project directory (raw cmake, so the compiler
# diagnostics are visible, CRITICAL RULE 11), tees the output to
# <project-dir>/<config>/build.log, verifies that an .elf or .bin exists and
# journals the result. The arguments, the KEY=VALUE lines and the exit codes are
# unchanged.
#
# Usage:
#   bash build_project.sh <project-dir> [config]
#     <project-dir>  Path to the freestanding project (e.g. ./output/lpuart_gps).
#                    Defaults to ./output/<single-subdir> if exactly one exists.
#     [config]       CMake preset / build config name. Default: debug.
#
# Output (stdout, last lines, machine-readable):
#   BUILD_RESULT=pass|fail
#   BUILD_ARTIFACT=<path to .elf/.bin>   (only on pass)
#   BUILD_LOG=<path to build.log>
#   BUILD_DIR=<the config's build directory>
#   BUILD_COMPILE_COMMANDS=<path to compile_commands.json>   (only when written)
#
# Exit codes: 0 = pass, 1 = build failed or no artifact, 2 = usage / setup.
# Set BOARDMIG_PYTHON to use a specific interpreter.
# =============================================================================

SELF="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd -P)"

# Find a Python 3: $BOARDMIG_PYTHON first, then python3, then python.
PY="${BOARDMIG_PYTHON:-}"
if [ -z "$PY" ]; then
    for cand in python3 python; do
        if command -v "$cand" >/dev/null 2>&1 &&
           "$cand" -c 'import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)' >/dev/null 2>&1; then
            PY="$cand"
            break
        fi
    done
fi

if [ -z "$PY" ]; then
    echo "ERROR: Python 3 not found (command: python3 or python); set BOARDMIG_PYTHON." >&2
    echo "BUILD_RESULT=fail"
    exit 2
fi

exec "$PY" "$SELF/bm.py" build "$@"
