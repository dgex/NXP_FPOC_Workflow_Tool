#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""Config core - library form of the config agent.

Generates pin_mux.c/h and clock_config.c/h by injecting a Claude-supplied
pin_info into an NXP `.mex` template and invoking NXP Config Tools headless.

This module is fully decoupled from any LLM: it performs deterministic compute
only. Pin analysis (the `pin_info` JSON) is produced by the agent and passed in
verbatim.

Data layout (resolved from MCUX_CONFIG_DATA, default ./data next to this file):
    data/devices/<soc>.json
    data/configagent_templates/<processor>.mex
    data/configagent_boards/<board>.json

Public entry point:
    generate_config(soc_part_number, board_name, pin_info, output_dir) -> dict

Guarantees (Step 4 of the improvement plan):
  * the starting .mex is created by the installed Config Tools themselves
    (-MCU/-SDKversion/-Board/-PartNum with -ExportMEX), so it always matches
    the installed tool and data release. The bundled 25.09 templates are used
    only when that creation fails, and then a warning says so;
  * pin names, packages and signals come from the installed tool data
    (mcu_data_<version>/.../signal_configuration.xml); the bundled device files
    are the offline fallback and a warning says when they were used;
  * every requested (ip, pin) is either generated or reported - nothing is
    dropped silently. A request the device data cannot satisfy fails before the
    tool runs (PIN_NOT_FOUND, IP_NOT_ON_PIN); a request the tool dropped anyway
    is caught after generation by comparing pin_mux.c with pin_info (pin_check);
  * multi-core targets: the files of the template's selected core are returned
    (<out>/<core>/board/), the other cores' files are listed, not lost;
  * the Config Tools install is located by config_tools.py (newest installed
    version unless a path or version is given) and its version is reported;
  * a hung tool is killed together with its child processes.

There is intentionally NO GPIO fallback retry. On failure the result carries
structured errors; the caller fixes pin_info and calls again.
"""

import json
import re
import os
import sys
import subprocess
import shutil
import logging
from typing import Dict, Any, List, Optional, Tuple
from pathlib import Path

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from xml.sax.saxutils import quoteattr  # noqa: E402

from pin_validator import PinValidator, PinInfo  # noqa: E402
import config_tools  # noqa: E402
import mcu_data  # noqa: E402
import pin_data  # noqa: E402
import pin_check  # noqa: E402
import clock_check  # noqa: E402

logger = logging.getLogger(__name__)

OUTPUT_FILES = ("pin_mux.c", "pin_mux.h", "clock_config.c", "clock_config.h")

DATA_DIR = Path(
    os.environ.get("MCUX_CONFIG_DATA")
    or (Path(__file__).resolve().parent / "data")
).resolve()


def _kill_tree(proc: "subprocess.Popen") -> None:
    """Kill a process and everything it started (the tool launches a JVM)."""
    try:
        if sys.platform.startswith("win"):
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)],
                           capture_output=True, timeout=30)
        else:
            import signal
            os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except Exception as exc:  # noqa: BLE001 - best effort
        logger.warning("Could not kill process tree: %s", exc)
        try:
            proc.kill()
        except Exception:  # noqa: BLE001
            pass


def run_tool(cmd: List[str], timeout_s: int) -> Tuple[int, str, str]:
    """Run a command with a timeout. Returns (returncode, stdout, stderr).

    Raises subprocess.TimeoutExpired after killing the whole process tree.
    stdin is closed so the tool can never wait for input.
    """
    kwargs: Dict[str, Any] = {}
    if not sys.platform.startswith("win"):
        kwargs["start_new_session"] = True
    proc = subprocess.Popen(
        cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
        stderr=subprocess.PIPE, universal_newlines=True, **kwargs)
    try:
        out, err = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        _kill_tree(proc)
        try:
            proc.communicate(timeout=15)
        except Exception:  # noqa: BLE001
            pass
        raise
    return proc.returncode, out or "", err or ""


class ConfigGenerator:
    """Generate pin_mux and clock_config using NXP Config Tools.

    NOTE: does NOT call any LLM. `pin_info` must be provided by the caller.
    """

    def __init__(
        self,
        config_tools_version: Optional[str] = None,
        template_dir: Optional[str] = None,
        devices_dir: Optional[str] = None,
        boards_dir: Optional[str] = None,
        output_dir: Optional[str] = None,
        tools_path: Optional[str] = None,
        new_configuration: bool = True,
        mcu_data_dir: Optional[str] = None,
    ):
        self.template_dir = Path(template_dir) if template_dir else \
            DATA_DIR / "configagent_templates"
        self.devices_dir = Path(devices_dir) if devices_dir else \
            DATA_DIR / "devices"
        self.boards_dir = Path(boards_dir) if boards_dir else \
            DATA_DIR / "configagent_boards"
        self.output_dir = Path(output_dir) if output_dir else \
            Path("./config_output")

        self.config_tools_soc = ""
        self.selected_core = ""
        self.device_file: Optional[Path] = None
        self.warnings: List[Dict[str, str]] = []
        self._config_tools_errors: List[str] = []
        self.new_configuration = new_configuration
        self.configuration: Dict[str, Any] = {}
        self.pin_source: Dict[str, Any] = {}
        self._target: Optional[str] = None
        self._pin_cache: Optional[Tuple[Optional[List[Dict[str, Any]]], Dict[str, Any]]] = None
        self._board = ""
        self._creation_notes: List[str] = []
        self._mcu_data_dir = mcu_data_dir

        self.tools_info = config_tools.find_config_tools(
            explicit_path=tools_path, version=config_tools_version)
        self.config_tools_executable = (
            self.tools_info.get("executable") if self.tools_info.get("ok") else None)
        self.config_tools_version = self.tools_info.get("version", "")
        self.data_root = mcu_data.data_root(self.config_tools_version, mcu_data_dir)

        logger.info("ConfigGenerator initialized: tools=%s data_root=%s",
                    self.tools_info, self.data_root)

    # ------------------------------------------------------------ pin data
    def target_soc(self, soc: str, board: str) -> str:
        """The part the run is about (the board's default part wins), once."""
        if self._target is None:
            self._board = board
            self._target = self._check_soc_board_compatibility(soc, board) or soc
            self.config_tools_soc = self._target
        return self._target

    def get_pin_data(self, soc: str, board: str
                     ) -> Tuple[Optional[List[Dict[str, Any]]], Dict[str, Any]]:
        """Pin table for the run: installed tool data first, bundled files second.

        Returns (data or None, source) with source = {source: installed|bundled|none,
        path, part?, tool_version}. A bundled result adds the PIN_DATA_BUNDLED warning
        when a tool is installed (the data may be older than the tool).
        """
        if self._pin_cache is not None:
            return self._pin_cache
        target = self.target_soc(soc, board)
        mcu = mcu_data.mcu_name(target, self.data_root)
        if self.data_root is not None and mcu:
            part = mcu_data.resolve_part(self.data_root, mcu, target)
            if part:
                data, path, note = mcu_data.load_pins(self.data_root, mcu, part)
                if data:
                    self._pin_cache = (data, {
                        "source": "installed", "part": part, "path": str(path),
                        "tool_version": self.config_tools_version})
                    return self._pin_cache
                self._add_warning("PIN_DATA_UNREADABLE", note)
        data, path, note = pin_data.load_device(self.devices_dir, target)
        if data is None:
            self._pin_cache = (None, {"source": "none", "note": note})
            return self._pin_cache
        self.device_file = path
        source = {"source": "bundled", "path": str(path),
                  "tool_version": self.config_tools_version}
        if self.config_tools_executable:
            why = ("the installed tool data folder for %s was not found"
                   % self.config_tools_version if self.data_root is None else
                   "part %s is not installed in the tool data yet" % target)
            self._add_warning(
                "PIN_DATA_BUNDLED",
                "Pin data comes from the bundled device file %s, not from Config Tools "
                "%s (%s); the bundled data may be older"
                % (Path(path).name, self.config_tools_version or "?", why))
        self._pin_cache = (data, source)
        return self._pin_cache

    # ------------------------------------------------------------------ main
    def generate(
        self,
        soc_part_number: str,
        board_name: str,
        pin_info: List[Dict[str, Any]],
        board_info_path: Optional[str] = None,
    ) -> Dict[str, Any]:
        """Generate configuration files. See module docstring."""
        if self.output_dir.exists():
            shutil.rmtree(str(self.output_dir))
        self.output_dir.mkdir(parents=True, exist_ok=True)

        if not pin_info:
            return {"success": False, "error": "No pin_info provided."}

        if not self.config_tools_executable:
            return {"success": False,
                    "error": self.tools_info.get("error", "Config Tools not found"),
                    "tools_error": True}

        # 1. match every request against the pin data BEFORE any tool run
        data, source = self.get_pin_data(soc_part_number, board_name)
        if data is None:
            return {"success": False,
                    "error": "No pin data for %s: %s" % (
                        self.target_soc(soc_part_number, board_name), source.get("note", ""))}
        matched, problems = self._match(data, pin_info)
        if problems:
            return self._problem_result(problems)

        # 2. the starting configuration: created by the installed tool, or the
        #    bundled template when that fails
        work_mex = self._create_configuration(soc_part_number, board_name)
        if work_mex is None:
            template = self._find_template(soc_part_number, board_name)
            if not template:
                return {
                    "success": False,
                    "error": "The installed tool could not create a configuration (%s) and "
                             "no bundled template exists for %s on %s" % (
                                 "; ".join(self._creation_notes) or "not tried",
                                 soc_part_number, board_name),
                }

        # the first creation may have downloaded the MCU data: look again
        if self._pin_cache is not None and self._pin_cache[1].get("source") == "bundled":
            self.warnings = [w for w in self.warnings if w["code"] != "PIN_DATA_BUNDLED"]
            self._pin_cache = None
            self.data_root = mcu_data.data_root(self.config_tools_version, self._mcu_data_dir)
            data, source = self.get_pin_data(soc_part_number, board_name)
            matched, problems = self._match(data or [], pin_info)
            if problems:
                return self._problem_result(problems)

        try:
            if work_mex is not None:
                self._inject_pins_new(work_mex, matched)
            else:
                work_mex, problems = self._update_template(template, matched)
        except Exception as e:  # noqa: BLE001
            logger.error("Template update failed: %s", e)
            return {"success": False, "error": f"Template update failed: {e}"}

        self._check_package(source)
        self.pin_source = dict(source)
        self._run_config_tools(work_mex)
        return self._collect_results(soc_part_number)

    def _add_warning(self, code: str, message: str) -> None:
        item = {"code": code, "message": message}
        if item not in self.warnings:
            self.warnings.append(item)

    def _check_package(self, source: Dict[str, Any]) -> None:
        """Warn when the package of the configuration is not the package of the
        pin data the requests were matched against (pin_num would not fit)."""
        package = (self.configuration.get("package") or "").upper()
        part = (source.get("part") or (Path(source["path"]).stem if source.get("path") else "")).upper()
        if package and part and not (part.startswith(package) or package.startswith(part)):
            self._add_warning(
                "PACKAGE_MISMATCH",
                "The configuration uses package %s but the pin data is for %s: pin_num "
                "values may not match the package" % (package, part))

    def _match(self, data: List[Dict[str, Any]], pin_info: List[Dict[str, Any]]
               ) -> Tuple[List[Dict[str, Any]], List[Dict[str, Any]]]:
        matched, problems = pin_data.match_requested(data, pin_info)
        for item in matched:
            if item.get("note"):
                self._add_warning("IP_AMBIGUOUS", item["note"])
        return matched, problems

    @staticmethod
    def _problem_result(problems: List[Dict[str, Any]]) -> Dict[str, Any]:
        return {"success": False, "request_problems": problems,
                "error": "%d requested pin(s) cannot be generated" % len(problems)}

    # ------------------------------------------------- new configuration (F8)
    @staticmethod
    def _versions_differ(left: str, right: str) -> bool:
        """True when two release numbers differ in major.minor (25.09.10 vs 26.09)."""
        if not left or not right or "unknown" in (left, right):
            return False
        return config_tools.version_key(left)[:2] != config_tools.version_key(right)[:2]

    def _create_configuration(self, soc: str, board: str) -> Optional[str]:
        """Ask the installed tool for a new configuration of this part.

        Tried in order: with the requested board (keeps the board's clock
        configurations), with an installed EVK of the same MCU (same reason; a
        warning names it), then with the MCU only. A result is accepted only
        when the tool really created what was asked for (the tool exits 0 with
        an empty file for an unknown MCU or board). Returns the .mex path, or
        None (notes explain why).
        """
        self._creation_notes = []
        if not self.new_configuration:
            self._creation_notes.append("disabled by the caller")
            return None
        target = self.target_soc(soc, board)
        mcu = mcu_data.mcu_name(target, self.data_root)
        if not mcu:
            self._creation_notes.append("cannot derive the tool's MCU name from %s" % target)
            return None
        part = mcu_data.resolve_part(self.data_root, mcu, target)
        work_dir = self.output_dir / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        mex_path = work_dir / "new_configuration.mex"
        timeout_s = int(os.getenv("MCUX_CONFIG_TOOLS_TIMEOUT", "240"))

        attempts: List[Optional[str]] = [board] if board else []
        substitutes = [b for b in mcu_data.installed_boards(self.data_root, mcu)
                       if b.upper() != (board or "").upper()]
        if substitutes:
            attempts.append(substitutes[0])
        attempts.append(None)
        for board_arg in attempts:
            label = "board %s" % board_arg if board_arg else "MCU only"
            cmd = [self.config_tools_executable, "-noSplash",
                   "-MCU", mcu, "-SDKversion", mcu_data.MCU_DATA_ID]
            if board_arg:
                cmd += ["-Board", board_arg]
            if part:
                cmd += ["-PartNum", part]
            cmd += ["-HeadlessTool", "Pins", "-ExportMEX", str(mex_path)]
            if mex_path.exists():
                mex_path.unlink()
            logger.info("Running: %s", " ".join(cmd))
            try:
                rc, out, err = run_tool(cmd, timeout_s)
            except subprocess.TimeoutExpired:
                self._creation_notes.append("%s: timed out after %ss" % (label, timeout_s))
                continue
            except OSError as e:
                self._creation_notes.append("%s: could not start: %s" % (label, e))
                continue
            if rc != 0:
                tail = (err or out).strip().splitlines()
                self._creation_notes.append("%s: exit code %d%s" % (
                    label, rc, (" - " + tail[-1]) if tail else ""))
                continue
            if not mex_path.exists():
                self._creation_notes.append("%s: no .mex was written" % label)
                continue
            text = mex_path.read_text(encoding="utf-8", errors="replace")
            info = mcu_data.mex_info(text)
            bad = mcu_data.check_new_mex(info, mcu, board_arg)
            if bad:
                self._creation_notes.append("%s: %s" % (label, "; ".join(bad)))
                continue
            if board and board_arg and board_arg.upper() != board.upper():
                self._add_warning(
                    "BOARD_SUBSTITUTED",
                    "The tool has no usable configuration for board %s (%s); the "
                    "configuration of %s, an EVK with the same MCU, was used, so the "
                    "clock configurations are those of %s and need review"
                    % (board, "; ".join(self._creation_notes), board_arg, board_arg))
            elif board and not board_arg:
                self._add_warning(
                    "BOARD_NOT_USED",
                    "The tool has no usable configuration for board %s (%s); the "
                    "configuration was created for the MCU only, so the board's own "
                    "clock configurations are not included"
                    % (board, "; ".join(self._creation_notes)))
            if self._versions_differ(info.get("data_version", ""), self.config_tools_version):
                self._add_warning(
                    "DATA_VERSION_MISMATCH",
                    "The created configuration carries data release %s but Config Tools "
                    "%s is running" % (info.get("data_version"), self.config_tools_version))
            self.selected_core = info.get("core", "")
            self.configuration = {
                "mode": "new_configuration",
                "processor": info.get("processor"),
                "package": info.get("package"),
                "board": info.get("board"),
                "core": info.get("core"),
                "data_version": info.get("data_version"),
                "clock_configurations": re.findall(
                    r'<clock_configuration name="([^"]+)"', text),
                "attempts": list(self._creation_notes),
            }
            return str(mex_path)
        return None

    def _inject_pins_new(self, mex_path: str, matched: List[Dict[str, Any]]) -> None:
        """Replace the functions list of a created configuration by one function
        that holds the requested pins (the board's own sample pins are dropped)."""
        with open(mex_path, "r", encoding="utf-8") as handle:
            text = handle.read()
        start = text.find("<functions_list>")
        end = text.find("</functions_list>")
        if start < 0 or end < 0:
            raise ValueError("No <functions_list> in the created configuration")
        core = mcu_data.mex_info(text).get("core", "")
        core_xml = ("<coreID>%s</coreID>" % core) if core else ""
        function = (
            '<function name="BOARD_InitPins">'
            "<description>Configures pin routing and optionally pin electrical features."
            "</description>"
            "<options><callFromInitBoot>true</callFromInitBoot>%s"
            "<enableClock>true</enableClock></options>"
            "<pins>\n%s\n</pins></function>" % (core_xml, self._generate_pins_xml(matched)))
        text = text[:start] + "<functions_list>" + function + text[end:]
        with open(mex_path, "w", encoding="utf-8") as handle:
            handle.write(text)

    # -------------------------------------------------------------- template
    def _find_template(self, soc: str, board: str) -> Optional[str]:
        self.config_tools_soc = self.target_soc(soc, board)
        if not self.config_tools_soc:
            logger.error("No compatible SoC found for %s on %s", soc, board)
            return None

        soc_patterns = [r'MCX[A-Z]\d+', r'MIMXRT\d+', r'LPC\d+']
        for pattern in soc_patterns:
            match = re.search(pattern, self.config_tools_soc, re.IGNORECASE)
            if match:
                processor = match.group()
                template_path = self.template_dir / f"{processor}.mex"
                if template_path.exists():
                    return str(template_path)
                if processor[-1].isdigit():
                    generic_path = self.template_dir / f"{processor[:-1]}.mex"
                    if generic_path.exists():
                        return str(generic_path)

        logger.error("No template found for %s", self.config_tools_soc)
        return None

    def _check_soc_board_compatibility(self, soc: str, board: str) -> str:
        soc_file = self.devices_dir / f"{soc}.json"
        board_file = self.boards_dir / f"{board}.json"

        if board_file.exists():
            try:
                with open(str(board_file), 'r', encoding='utf-8') as f:
                    board_data = json.load(f)
                default_soc = board_data.get("default_soc", "")
                if default_soc:
                    if default_soc != soc:
                        self._add_warning(
                            "SOC_REPLACED_BY_BOARD_DEFAULT",
                            "Board %s uses its default part %s instead of the "
                            "requested %s" % (board, default_soc, soc))
                    return default_soc
            except Exception as e:  # noqa: BLE001
                logger.warning("Failed to read board file: %s", e)

        if soc_file.exists():
            return soc

        try:
            for filename in sorted(os.listdir(str(self.devices_dir))):
                if filename.endswith('.json'):
                    base_name = filename[:-5]
                    if base_name.startswith(soc) or soc.startswith(base_name):
                        return base_name
        except Exception as e:  # noqa: BLE001
            logger.warning("Fuzzy matching failed: %s", e)
        return ""

    def _update_template(
        self, template: str, matched: List[Dict[str, Any]]
    ) -> Tuple[str, List[Dict[str, Any]]]:
        """Fallback: copy the bundled template and inject the matched pins."""
        work_dir = self.output_dir / "work"
        work_dir.mkdir(parents=True, exist_ok=True)
        work_template = work_dir / Path(template).name
        shutil.copy(template, str(work_template))

        with open(str(work_template), 'r', encoding='utf-8') as f:
            content = f.read()
        info = mcu_data.mex_info(content)
        self.selected_core = info.get("core", "")
        source = self._pin_cache[1] if self._pin_cache else {}
        device = source.get("part") or (Path(source["path"]).stem if source.get("path") else "")
        if info.get("package") and device and not device.upper().startswith(info["package"].upper()):
            self._add_warning(
                "PACKAGE_MISMATCH",
                "Template package %s differs from the pin data part %s: pin_num "
                "values may not match the package" % (info["package"], device))
        if self.new_configuration:
            self._add_warning(
                "TEMPLATE_FALLBACK",
                "Config Tools %s could not create a configuration (%s); the bundled template "
                "%s (data release %s) was used" % (
                    self.config_tools_version or "?",
                    "; ".join(self._creation_notes) or "not tried",
                    Path(template).name, info.get("data_version") or "?"))
        else:
            self._add_warning(
                "TEMPLATE_REQUESTED",
                "The bundled template %s (data release %s) was used because a new "
                "configuration was not requested" % (
                    Path(template).name, info.get("data_version") or "?"))
        if self._versions_differ(info.get("data_version", ""), self.config_tools_version):
            self._add_warning(
                "TEMPLATE_VERSION_MISMATCH",
                "The bundled template was saved by data release %s but Config Tools %s is "
                "installed; the generated files may differ from what the tool produces "
                "for a new configuration" % (info.get("data_version"), self.config_tools_version))
        self.configuration = {
            "mode": "bundled_template",
            "template": Path(template).name,
            "processor": info.get("processor"),
            "package": info.get("package"),
            "board": info.get("board"),
            "core": info.get("core"),
            "data_version": info.get("data_version"),
            "clock_configurations": re.findall(r'<clock_configuration name="([^"]+)"', content),
            "attempts": list(self._creation_notes),
        }

        self._insert_pins_into_template(str(work_template), self._generate_pins_xml(matched))
        return str(work_template), []

    def _generate_pins_xml(self, matched: List[Dict[str, Any]]) -> str:
        lines = []
        for item in matched:
            lines.append(
                "<pin peripheral=%s signal=%s pin_num=%s pin_signal=%s/>" % (
                    quoteattr(str(item["peripheral"])), quoteattr(str(item["signal"])),
                    quoteattr(str(item["pin_num"])), quoteattr(str(item["pin_signal"]))))
        return "\n".join(lines)

    def _insert_pins_into_template(self, template_path: str, pins_xml: str) -> None:
        with open(template_path, 'r', encoding='utf-8') as f:
            content = f.read()

        pins_tag = "<pins>"
        if pins_tag not in content:
            raise ValueError("No <pins> tag found in template")
        indented_pins = "\n".join(
            f"    {line}" for line in pins_xml.split("\n") if line.strip()
        )
        content = content.replace(pins_tag, f"{pins_tag}\n{indented_pins}", 1)
        with open(template_path, 'w', encoding='utf-8') as f:
            f.write(content)

    # ------------------------------------------------------------------ tool
    def _run_config_tools(self, template: str) -> None:
        self._config_tools_errors = []
        timeout_s = int(os.getenv("MCUX_CONFIG_TOOLS_TIMEOUT", "240"))

        for tool in ("Pins", "Clocks"):
            cmd = [
                self.config_tools_executable,
                "-noSplash",
                "-Load", template,
                "-HeadlessTool", tool,
                "-ExportSrc", str(self.output_dir),
            ]
            logger.info("Running: %s", " ".join(cmd))
            try:
                rc, out, err = run_tool(cmd, timeout_s)
            except subprocess.TimeoutExpired:
                self._config_tools_errors.append(
                    f"{tool} generation timed out after {timeout_s}s (process tree killed)")
                continue
            except OSError as e:
                self._config_tools_errors.append(f"{tool} generation could not start: {e}")
                continue
            if rc != 0:
                tail = (err or out).strip().splitlines()
                detail = tail[-1] if tail else f"exit code {rc}"
                self._config_tools_errors.append(f"{tool} generation failed: {detail}")

    # --------------------------------------------------------------- results
    def _core_dirs(self) -> Dict[str, Path]:
        """Export folders by core id: <out>/<core>/board and <out>/board."""
        found: Dict[str, Path] = {}
        try:
            children = sorted(p for p in self.output_dir.iterdir() if p.is_dir())
        except OSError:
            return found
        for child in children:
            board = child / "board"
            if child.name != "board" and board.is_dir():
                found[child.name] = board
        if (self.output_dir / "board").is_dir():
            found.setdefault("", self.output_dir / "board")
        return found

    def _collect_results(self, soc: str) -> Dict[str, Any]:
        cores = self._core_dirs()
        primary_dir: Optional[Path] = None
        primary_core = ""

        candidates: List[Tuple[str, Path]] = []
        if self.selected_core and self.selected_core in cores:
            candidates.append((self.selected_core, cores[self.selected_core]))
        for name, path in cores.items():
            if name and (name, path) not in candidates:
                candidates.append((name, path))
        if "" in cores:
            candidates.append(("", cores[""]))
        for name, path in candidates:
            if (path / "pin_mux.c").exists():
                primary_core, primary_dir = name, path
                break
        if primary_dir is None and candidates:
            primary_core, primary_dir = candidates[0]

        generated_files: Dict[str, str] = {}
        missing_files: List[str] = []
        for file in OUTPUT_FILES:
            file_path = (primary_dir / file) if primary_dir else None
            if file_path is not None and file_path.exists():
                generated_files[file] = str(file_path)
            else:
                missing_files.append(file)

        other_cores = {
            name: sorted(f for f in OUTPUT_FILES if (path / f).exists())
            for name, path in cores.items()
            if name and name != primary_core and path != primary_dir
        }

        success = len(missing_files) == 0
        errors = list(self._config_tools_errors)
        if success:
            message = "All files generated"
        else:
            message = "Missing: " + ", ".join(missing_files)
            if errors:
                message += " | Config Tools: " + "; ".join(errors)

        return {
            "success": success,
            "config_dir": str(primary_dir) if (success and primary_dir) else None,
            "core": primary_core,
            "other_cores": other_cores,
            "target_chip": soc,
            "config_files": generated_files,
            "missing_files": missing_files,
            "config_tools_errors": errors,
            "message": message,
        }


def _run_pin_validation(
    soc_part_number: str, pin_info: List[Dict[str, Any]],
    device_data: Optional[List[Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Run device-data based pin validation (pure, no LLM)."""
    pin_configs = [
        PinInfo(
            ip=item.get("ip", ""),
            pins=item.get("pins", []),
            signal=item.get("signal"),
            options=item.get("options", {}),
        )
        for item in pin_info
    ]
    validator = PinValidator(soc_part_number, device_data=device_data)
    is_valid, issues = validator.validate(pin_configs)
    return {
        "valid": is_valid,
        "errors": [
            {"code": i.code, "message": i.message, "suggestion": i.suggestion}
            for i in issues if i.severity == "error"
        ],
        "warnings": [
            {"code": i.code, "message": i.message, "suggestion": i.suggestion}
            for i in issues if i.severity != "error"
        ],
    }


def _fail(stage: str, pv: Dict[str, Any], errors: List[Dict[str, Any]],
          message: str, **extra: Any) -> Dict[str, Any]:
    result = {
        "ok": False,
        "stage": stage,
        "board_dir": None,
        "config_files": {},
        "missing_files": [],
        "pin_validation": pv,
        "output_validation": None,
        "errors": errors,
        "message": message,
    }
    result.update(extra)
    return result


def _run_clock_check(config_files: Dict[str, str], manifest: Dict[str, Any]) -> Dict[str, Any]:
    """Run clock_check on the generated clock_config.c/.h; add a one-line summary on failure."""
    expectations, problems = clock_check.extract_expectations(manifest)
    c_path = Path(config_files["clock_config.c"])
    h_file = config_files.get("clock_config.h")
    h_text = (Path(h_file).read_text(encoding="utf-8", errors="replace")
              if h_file and Path(h_file).is_file() else None)
    report = clock_check.check_clock_files(
        c_path.read_text(encoding="utf-8", errors="replace"), h_text, expectations, problems)
    if report["errors"]:
        report["configuration_summary"] = clock_check.failure_hint(report, expectations)
    return report


def generate_config(
    soc_part_number: str,
    board_name: str,
    pin_info: List[Dict[str, Any]],
    output_dir: str = "./config_output",
    tools_path: Optional[str] = None,
    tools_version: Optional[str] = None,
    new_configuration: bool = True,
    mcu_data_dir: Optional[str] = None,
    manifest: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """Top-level deterministic entry point.

    Steps:
      1. Pin validation against the pin data (installed tool data first,
         bundled device files as fallback). On failure return the structured
         errors (no automatic fallback).
      2. Match every request against the pin data, create a new configuration
         with the installed Config Tools (bundled template only if that fails),
         inject the matched pins and run the tool headless.
      3. Collect the 4 files of the configuration's core.
      4. Compare the generated pin_mux.c with pin_info (pin_check); any
         requested pin that is missing or on the wrong peripheral fails the run.

      5. When a manifest is given: compare its structured clock targets
         (board_map.clock_map[*].target / .config) with the generated
         clock_config.c (clock_check). Without targets this only adds a warning.

    new_configuration=False skips the tool's own creation and uses the bundled
    template (offline use, reproducing an old result).

    Returns {ok, stage, board_dir, core, other_cores, config_files,
             missing_files, pin_validation, output_validation, pin_check,
             clock_check, config_tools, configuration, pin_data, warnings,
             errors, message}
    """
    gen = ConfigGenerator(output_dir=output_dir, tools_path=tools_path,
                          config_tools_version=tools_version,
                          new_configuration=new_configuration,
                          mcu_data_dir=mcu_data_dir)
    tools_report = {
        "version": gen.config_tools_version,
        "executable": gen.config_tools_executable,
        "source": gen.tools_info.get("source"),
        "installed_versions": gen.tools_info.get("installed_versions", []),
    }
    device_data, _source = gen.get_pin_data(soc_part_number, board_name)
    pv = _run_pin_validation(soc_part_number, pin_info, device_data)
    if not pv["valid"]:
        return _fail("pin_validation", pv, pv["errors"],
                     "Pin validation failed. Fix pin_info and call again.",
                     config_tools=tools_report, warnings=list(gen.warnings))

    result = gen.generate(soc_part_number=soc_part_number, board_name=board_name,
                          pin_info=pin_info)
    warnings = list(gen.warnings)

    if result.get("tools_error"):
        return _fail("config_tools", pv,
                     [{"code": "CONFIG_TOOLS_NOT_FOUND", "message": result["error"]}],
                     result["error"], config_tools=tools_report, warnings=warnings)

    if result.get("request_problems"):
        return _fail("request_match", pv, result["request_problems"],
                     "Some requested pins cannot be generated for this part. "
                     "Fix pin_info and call again.",
                     config_tools=tools_report, warnings=warnings)

    missing_files = result.get("missing_files", [])
    config_files = result.get("config_files", {})
    out_val = {
        "all_present": len(missing_files) == 0 and bool(config_files),
        "files_present": sorted(config_files.keys()),
        "missing_files": missing_files,
    }
    config_tools_errors = result.get("config_tools_errors", [])

    if not result.get("success"):
        errors = []
        if result.get("error"):
            errors.append({"code": "GENERATION_FAILED", "message": result["error"]})
        if missing_files:
            errors.append({"code": "MISSING_FILES",
                           "message": "Missing: " + ", ".join(missing_files)})
        for cte in config_tools_errors:
            errors.append({"code": "CONFIG_TOOLS_ERROR", "message": cte})
        out = _fail("generation", pv, errors, result.get("message", "Generation failed."),
                    config_tools=tools_report, warnings=warnings)
        out.update({"config_files": config_files, "missing_files": missing_files,
                    "output_validation": out_val})
        return out

    # Post-generation check: nothing requested may have been dropped.
    pin_mux_path = Path(config_files["pin_mux.c"])
    generated = pin_check.parse_pin_mux(
        pin_mux_path.read_text(encoding="utf-8", errors="replace"))
    pc_errors, pc_warnings = pin_check.check_pin_info(pin_info, generated)
    if not generated:
        pc_errors.append({"code": "NO_PIN_LIST",
                          "message": "No pin_list block found in the generated pin_mux.c"})
    pin_check_report = {"pins_generated": len(generated),
                        "errors": pc_errors, "warnings": pc_warnings}
    if pc_errors:
        out = _fail("pin_check", pv, pc_errors,
                    "Config Tools did not generate every requested pin. "
                    "Fix pin_info and call again.",
                    config_tools=tools_report, warnings=warnings,
                    pin_check=pin_check_report)
        out.update({"config_files": config_files, "output_validation": out_val,
                    "board_dir": result.get("config_dir")})
        return out

    clock_check_report = None
    if manifest is not None:
        clock_check_report = _run_clock_check(config_files, manifest)
        warnings = warnings + [
            {"code": w["code"], "message": w["message"]}
            for w in clock_check_report["warnings"]]
        if clock_check_report["errors"]:
            hint = clock_check_report.get("configuration_summary") or ""
            out = _fail("clock_check", pv, clock_check_report["errors"],
                        "The generated clock configuration does not match the manifest "
                        "clock targets. " + ("Configurations in the file: %s. " % hint
                                              if hint else "") +
                        "Fix the targets or choose another board or configuration.",
                        config_tools=tools_report, warnings=warnings,
                        pin_check=pin_check_report, clock_check=clock_check_report)
            out.update({"config_files": config_files, "output_validation": out_val,
                        "board_dir": result.get("config_dir")})
            return out

    return {
        "ok": True,
        "stage": "done",
        "board_dir": result.get("config_dir"),
        "core": result.get("core", ""),
        "other_cores": result.get("other_cores", {}),
        "config_files": config_files,
        "missing_files": [],
        "pin_validation": pv,
        "output_validation": out_val,
        "pin_check": pin_check_report,
        "clock_check": clock_check_report,
        "config_tools": tools_report,
        "configuration": gen.configuration,
        "pin_data": gen.pin_source,
        "warnings": warnings,
        "errors": [],
        "message": "All 4 files generated.",
    }
