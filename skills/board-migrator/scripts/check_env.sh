#!/bin/bash
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
# =============================================================================
# Board Migrator - Phase 0 Preflight Environment Check (wrapper)
# =============================================================================
#
# Since Step 10 this file only finds a Python 3 and hands over to bm.py, the one
# implementation that runs on Windows, Linux and macOS:
#
#   python bm.py env [--config <cfg.json>] [--quiet]
#
# The arguments, the KEY=VALUE lines (SKILL_DIR, JSONSCHEMA, ENV_CHECK_RESULT)
# and the exit codes (0 = ok, 30 = an essential tool is missing) are unchanged.
#
# Usage:
#   bash check_env.sh                        # Human-readable output
#   bash check_env.sh --quiet                # Only KEY=VALUE lines on stdout
#   bash check_env.sh --config <cfg.json>    # Prefer tool paths + env from the
#                                            # OPTIONAL migration config JSON
#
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
    echo "[FAIL]  Python 3 not found (command: python3 or python). Install Python 3.8 or newer," >&2
    echo "        or set BOARDMIG_PYTHON to the interpreter." >&2
    echo "ENV_CHECK_RESULT=fail"
    exit 30
fi

exec "$PY" "$SELF/bm.py" env "$@"
