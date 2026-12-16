@echo off
REM
REM Copyright 2026 NXP
REM
REM NXP Proprietary. This software is owned or controlled by NXP and may only
REM be used strictly in accordance with the applicable license terms.
REM
REM ============================================================================
REM Board Migrator - Standardized project BUILD + VERIFY (Phase 7) - Windows wrapper
REM ============================================================================
REM Since Step 10 this file only finds a Python 3 and hands over to bm.py, the one
REM implementation that runs on Windows, Linux and macOS:
REM
REM   python bm.py build <project-dir> [config]
REM
REM bm.py builds from INSIDE the project directory (raw cmake, so the compiler
REM diagnostics are visible, CRITICAL RULE 11), writes the output to
REM <project-dir>\<config>\build.log, verifies that an .elf or .bin exists and
REM journals the result. The arguments, the KEY=VALUE lines and the exit codes
REM are unchanged.
REM
REM Usage:
REM   build_project.bat <project-dir> [config]
REM     <project-dir>  Path to the freestanding project (e.g. .\output\lpuart_gps).
REM     [config]       CMake preset / build config name. Default: debug.
REM
REM Output (stdout, last lines, machine-readable):
REM   BUILD_RESULT=pass^|fail
REM   BUILD_ARTIFACT=<path to .elf/.bin>   (only on pass)
REM   BUILD_LOG=<path to build.log>
REM   BUILD_DIR=<the config's build directory>
REM   BUILD_COMPILE_COMMANDS=<path to compile_commands.json>   (only when written)
REM
REM Exit codes: 0 = pass, 1 = fail (build error or no artifact), 2 = usage/setup.
REM Set BOARDMIG_PYTHON to use a specific interpreter.
REM ============================================================================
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
echo ERROR: Python 3 not found (command: python, python3 or py -3); set BOARDMIG_PYTHON.>&2
echo BUILD_RESULT=fail
exit /b 2

:havepy
%PY% "%SELF%bm.py" build %*
exit /b %errorlevel%
