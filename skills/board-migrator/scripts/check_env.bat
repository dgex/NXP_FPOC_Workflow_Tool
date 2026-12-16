@echo off
REM
REM Copyright 2026 NXP
REM
REM NXP Proprietary. This software is owned or controlled by NXP and may only
REM be used strictly in accordance with the applicable license terms.
REM
REM ==========================================================================
REM Board Migrator - Phase 0 Preflight Environment Check (Windows wrapper)
REM ==========================================================================
REM Since Step 10 this file only finds a Python 3 and hands over to bm.py, the
REM one implementation that runs on Windows, Linux and macOS:
REM
REM   python bm.py env [--config <cfg.json>] [--quiet]
REM
REM The arguments, the KEY=VALUE lines (SKILL_DIR, JSONSCHEMA, ENV_CHECK_RESULT)
REM and the exit codes (0 = ok, 30 = an essential tool is missing) are unchanged.
REM
REM Usage:
REM   check_env.bat                       Human-readable output
REM   check_env.bat --quiet               Only KEY=VALUE lines on stdout
REM   check_env.bat --config <cfg.json>   Prefer tool paths + env from the
REM                                       OPTIONAL migration config JSON
REM
REM Set BOARDMIG_PYTHON to use a specific interpreter.
REM ==========================================================================
setlocal
set "SELF=%~dp0"

REM Find a Python 3: %BOARDMIG_PYTHON% first, then python, python3, py -3.
REM (python3 can be the Microsoft Store stub, so each one is run once to test it.)
if defined BOARDMIG_PYTHON goto :usegiven
python -c "import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python" & goto :havepy
python3 -c "import sys; sys.exit(0 if sys.version_info[0] == 3 else 1)" >nul 2>&1
if not errorlevel 1 set "PY=python3" & goto :havepy
py -3 -c "import sys" >nul 2>&1
if not errorlevel 1 set "PY=py -3" & goto :havepy
goto :nopy

:usegiven
set PY="%BOARDMIG_PYTHON%"
goto :havepy

:nopy
echo [FAIL]  Python 3 not found (command: python, python3 or py -3). Install Python 3.8 or newer,
echo         or set BOARDMIG_PYTHON to the interpreter.
echo ENV_CHECK_RESULT=fail
exit /b 30

:havepy
%PY% "%SELF%bm.py" env %*
exit /b %errorlevel%
