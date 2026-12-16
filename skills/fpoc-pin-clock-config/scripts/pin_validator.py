#!/usr/bin/env python3
#
# Copyright 2026 NXP
#
# NXP Proprietary. This software is owned or controlled by NXP and may only
# be used strictly in accordance with the applicable license terms.
#
"""
Pin Validator - SDK Family-Aware Pin Configuration Validation

Validates pin configurations based on SDK family-specific rules:
- MCXA: GPIO clocks enabled in pin_mux.c
- MCXN: Check for dual-core considerations
- RT: Validate clock tree dependencies

Usage:
    # Validate pins from JSON file
    python pin_validator.py --soc MCXA153VLH --pins-file pins.json
    
    # Validate with verbose output
    python pin_validator.py --soc MCXA153VLH --pins-file pins.json --verbose
    
    # Check against device JSON
    python pin_validator.py --soc MCXA153VLH --pins-file pins.json --device-dir ./devices

Exit codes:
    0 - Validation passed
    1 - Validation failed
"""

import json
import re
import sys
import argparse
from pathlib import Path
from typing import Dict, List, Any, Optional, Tuple
from dataclasses import dataclass, field
from enum import Enum

_SCRIPT_DIR = str(Path(__file__).resolve().parent)
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

import pin_data  # noqa: E402  (import after sys.path setup)


class SDKFamily(Enum):
    """NXP SDK families."""
    MCXA = "mcxa"      # MCXA series (Cortex-M33)
    MCXN = "mcxn"      # MCXN series (dual-core)
    MCXC = "mcxc"      # MCXC series
    RT = "rt"          # i.MX RT series
    LPC = "lpc"        # LPC series
    KINETIS = "kinetis"  # Kinetis series
    UNKNOWN = "unknown"


@dataclass
class ValidationError:
    """Represents a validation error."""
    code: str
    message: str
    severity: str = "error"  # error, warning, info
    suggestion: Optional[str] = None


@dataclass
class PinInfo:
    """Represents a pin configuration."""
    ip: str
    pins: List[str]
    signal: Optional[str] = None
    options: Dict[str, Any] = field(default_factory=dict)


class PinValidator:
    """SDK family-aware pin configuration validator."""

    # Pin name patterns for different SDK families
    PIN_PATTERNS = {
        SDKFamily.MCXA: re.compile(r'^P\d+_\d+$'),  # MCX: P0_1, P3_12
        SDKFamily.MCXN: re.compile(r'^P\d+_\d+$'),  # MCX: P0_1, P3_12
        SDKFamily.MCXC: re.compile(r'^P\d+_\d+$'),  # MCX: P0_1, P3_12
        SDKFamily.RT: re.compile(r'^(P\d+_\d+|GPIO_[A-Z0-9_]+|GPIO_AD_[A-Z0-9_]+|GPIO_B[0-9]_[0-9]+|GPIO_SD_[A-Z0-9_]+|EMC_[A-Z0-9_]+|SEMC_[A-Z0-9_]+|FLEXSPI_[A-Z0-9_]+|USB_OTG[0-9]+_[A-Z0-9_]+|ENET_[A-Z0-9_]+|SAI[0-9]+_[A-Z0-9_]+|LPUART[0-9]+_[A-Z0-9_]+|LPSPI[0-9]+_[A-Z0-9_]+|LPI2C[0-9]+_[A-Z0-9_]+|FLEXCAN[0-9]+_[A-Z0-9_]+|USDHC[0-9]+_[A-Z0-9_]+|CSI_[A-Z0-9_]+|LCDIF_[A-Z0-9_]+|MIPI_[A-Z0-9_]+|SPDIF_[A-Z0-9_]+|JTAG_[A-Z0-9_]+|SWD_[A-Z0-9_]+|BOOT_MODE|BT_CFG[0-9]+|XTAL[IP]|RTC_XTAL[IO]|CCM_CLK[0-9]+_[PN]|ONOFF|PMIC_[A-Z0-9_]+|POR|WDOG[0-9]+_[A-Z0-9_]+|WAKEUP|EWM|DCDC|VDD[A-Z0-9_]*|NVCC_[A-Z0-9_]+|SD_PWREN|PERI_PWREN|PWR_CTL|RST_TGTMCU_B|AUD_INT|Backlight_CTL|LCM_PWR_EN|CTP_[A-Z0-9_]+|SD[0-9]+_[A-Z0-9_]+|FLEXIO[0-9]+_[A-Z0-9_]+|ARM_TRACE[0-9]+|SWO|TDO|TDI|TMS|TCK|nTRST|RTCK|EVENTO|EVENTI)$'),
        SDKFamily.LPC: re.compile(r'^P\d+_\d+$'),
        SDKFamily.KINETIS: re.compile(r'^P[A-Z0-9_]+'),
    }

    # SDK family detection from SoC name
    FAMILY_PATTERNS = {
        SDKFamily.MCXA: [r'^MCXA\d+', r'^MCXA\d+'],
        SDKFamily.MCXN: [r'^MCXN\d+'],
        SDKFamily.MCXC: [r'^MCXC\d+'],
        SDKFamily.RT: [r'^MIMXRT\d+', r'^MIMXRT\d+'],
        SDKFamily.LPC: [r'^LPC\d+'],
        SDKFamily.KINETIS: [r'^MK\d+', r'^K\d+'],
    }

    # IP availability by family
    FAMILY_IPS = {
        SDKFamily.MCXA: ["GPIO", "LPUART", "LPI2C", "LPSPI", "PWM", "CTIMER", "ADC", "DAC"],
        SDKFamily.MCXN: ["GPIO", "LPUART", "LPI2C", "LPSPI", "PWM", "CTIMER", "ADC", "FLEXCAN", "USB"],
        SDKFamily.MCXC: ["GPIO", "UART", "I2C", "SPI", "PWM", "ADC"],
        SDKFamily.RT: ["GPIO", "LPUART", "LPI2C", "LPSPI", "PWM", "ADC", "USB", "ENET", "SDIO", "FLEXSPI", "CSI", "LCDIF", "SAI", "SPDIF", "MIPI"],
    }

    def __init__(self, soc_part_number: str, devices_dir: Optional[Path] = None,
                 device_data: Optional[List[Dict[str, Any]]] = None):
        """
        Initialize validator for a specific SoC.

        Args:
            soc_part_number: SoC part number (e.g., MCXA153VLH)
            devices_dir: Directory containing device JSON files
            device_data: pin table already loaded by the caller (for example
                from the installed Config Tools data); when given, no device
                file is read
        """
        self.soc = soc_part_number
        self.family = self._detect_family(soc_part_number)
        self.devices_dir = devices_dir or self._default_devices_dir()
        self.errors: List[ValidationError] = []
        self.warnings: List[ValidationError] = []
        self.device_data = device_data if device_data else self._load_device_data()

    def _default_devices_dir(self) -> Path:
        """Get default devices directory (MCUXpresso-config-mcp/data/devices)."""
        import os
        base = os.environ.get("MCUX_CONFIG_DATA")
        if base:
            return Path(base) / "devices"
        return Path(__file__).parent / "data" / "devices"

    def _detect_family(self, soc: str) -> SDKFamily:
        """Detect SDK family from SoC name."""
        soc_upper = soc.upper()
        for family, patterns in self.FAMILY_PATTERNS.items():
            for pattern in patterns:
                if re.match(pattern, soc_upper):
                    return family
        return SDKFamily.UNKNOWN

    def _load_device_data(self) -> Optional[Dict]:
        """Load the device data (pin table) for this part, or None."""
        data, path, note = pin_data.load_device(self.devices_dir, self.soc)
        if data is None:
            if path is not None:
                self.warnings.append(ValidationError(
                    code="DEVICE_LOAD_FAILED",
                    message=note,
                    severity="warning"
                ))
            return None
        return data

    def validate_pin_format(self, pin_name: str) -> bool:
        """Name-shape hint, used only when there is no device data.

        Pin names differ per family (P1_8, PIO1_8, PTA5, GPIO_AD_B0_00), so a
        regular expression cannot decide legality. With device data the pin is
        checked against the data (validate_pin_exists); this check is then not
        used. Without data a mismatch is only a warning.
        """
        pattern = self.PIN_PATTERNS.get(self.family)
        if not pattern:
            return True
        if not pattern.match(pin_name):
            self.warnings.append(ValidationError(
                code="PIN_NAME_FORMAT",
                message=f"Pin name '{pin_name}' does not look like a "
                        f"{self.family.value.upper()} pin name",
                severity="warning",
                suggestion="Device data is missing, so the pin could not be checked; "
                           "use the spelling of the device (first segment of pin_signal)"
            ))
            return False
        return True

    def validate_pin_exists(self, pin_name: str) -> bool:
        """Validate pin exists in device (any segment of pin_signal)."""
        if not self.device_data:
            return True

        if pin_data.find_pin_entries(self.device_data, pin_name):
            return True

        alias = pin_data.alias_suggestion(self.device_data, pin_name)
        suggestion = (f"Use the device's own spelling: {alias}" if alias else
                      f"Check available pins in device JSON for {self.soc}")
        self.errors.append(ValidationError(
            code="PIN_NOT_FOUND",
            message=f"Pin {pin_name} not found in device {self.soc}",
            suggestion=suggestion
        ))
        return False

    def validate_ip_supported(self, ip_name: str) -> bool:
        """Validate the IP exists on this part.

        With device data the check is exact: the IP must be (part of) a
        peripheral name somewhere in the data. Without data it falls back to
        the family hint list and only warns.
        """
        if self.device_data:
            needle = ip_name.upper()
            names = set()
            for entry in self.device_data:
                names.update(str(n).upper() for n in entry.get("peripherals", {}))
            if any(needle in name for name in names):
                return True
            self.errors.append(ValidationError(
                code="IP_NOT_IN_DEVICE",
                message=f"IP '{ip_name}' is not a peripheral of {self.soc}",
                suggestion="Use a peripheral name from the device data, for example "
                           "the instance (LP_FLEXCOMM4, LPUART1, GPIO1, FLEXIO0)"
            ))
            return False

        if self.family == SDKFamily.UNKNOWN:
            return True  # Can't validate

        supported_ips = self.FAMILY_IPS.get(self.family, [])

        # Normalize IP name
        ip_upper = ip_name.upper()

        # Check exact match or common aliases
        for supported in supported_ips:
            if supported.upper() == ip_upper:
                return True

        # Check aliases
        aliases = {
            "UART": ["LPUART"],
            "I2C": ["LPI2C"],
            "SPI": ["LPSPI"],
            "TIMER": ["CTIMER", "PWM"],
        }

        for alias, equivalents in aliases.items():
            if ip_upper == alias:
                for eq in equivalents:
                    if eq in supported_ips:
                        return True

        self.warnings.append(ValidationError(
            code="IP_MAY_NOT_BE_SUPPORTED",
            message=f"IP '{ip_name}' may not be supported on {self.family.value.upper()} family",
            severity="warning",
            suggestion=f"Supported IPs for {self.family.value}: {', '.join(supported_ips)}"
        ))
        return True  # Warning only, not error

    def validate_pin_conflicts(self, pin_configs: List[PinInfo]) -> bool:
        """Validate no pin conflicts exist."""
        used_pins: Dict[str, str] = {}  # pin_name -> ip_name

        for config in pin_configs:
            for pin in config.pins:
                if pin in used_pins:
                    self.errors.append(ValidationError(
                        code="PIN_CONFLICT",
                        message=f"Pin {pin} is used by both {used_pins[pin]} and {config.ip}",
                        suggestion="Assign different pins to each peripheral"
                    ))
                    return False
                used_pins[pin] = config.ip

        return True

    def validate_family_specific_rules(self, pin_configs: List[PinInfo]) -> bool:
        """Apply family-specific validation rules."""
        if self.family == SDKFamily.MCXA:
            return self._validate_mcxa_rules(pin_configs)
        elif self.family == SDKFamily.MCXN:
            return self._validate_mcxn_rules(pin_configs)
        elif self.family == SDKFamily.RT:
            return self._validate_rt_rules(pin_configs)
        return True

    def _validate_mcxa_rules(self, pin_configs: List[PinInfo]) -> bool:
        """MCXA-specific validation rules."""
        valid = True

        # Check GPIO pins have proper initialization
        gpio_configs = [c for c in pin_configs if c.ip.upper() in ["GPIO", "gpio"]]

        if gpio_configs:
            # MCXA uses GPIO0, GPIO1, etc. - verify pins are on valid ports
            for config in gpio_configs:
                for pin in config.pins:
                    match = re.match(r'^P(\d+)_\d+$', pin)
                    if match:
                        port = int(match.group(1))
                        if port > 4:  # MCXA typically has ports 0-4
                            self.warnings.append(ValidationError(
                                code="MCXA_INVALID_PORT",
                                message=f"MCXA series typically doesn't have GPIO port {port}",
                                severity="warning",
                                suggestion="MCXA typically uses ports 0-4"
                            ))

        return valid

    def _validate_mcxn_rules(self, pin_configs: List[PinInfo]) -> bool:
        """MCXN-specific validation rules (dual-core considerations)."""
        # Check for dual-core considerations
        has_cm33_core0 = "cm33_core0" in self.soc.lower() or "MCXN" in self.soc.upper()

        if has_cm33_core0:
            # Warn about shared resources
            shared_resources = ["GPIO", "LPUART0", "LPI2C0"]
            for config in pin_configs:
                if config.ip.upper() in shared_resources:
                    self.warnings.append(ValidationError(
                        code="MCXN_SHARED_RESOURCE",
                        message=f"{config.ip} is a shared resource on dual-core MCXN",
                        severity="warning",
                        suggestion="Ensure resource sharing is properly configured between cores"
                    ))

        return True

    def _validate_rt_rules(self, pin_configs: List[PinInfo]) -> bool:
        """i.MX RT-specific validation rules."""
        # RT series has complex clock trees
        # Warn about clock dependencies
        return True

    def validate(self, pin_configs: List[PinInfo]) -> Tuple[bool, List[ValidationError]]:
        """
        Run all validations on pin configurations.

        Args:
            pin_configs: List of PinInfo objects

        Returns:
            Tuple of (is_valid, all_errors_and_warnings)
        """
        self.errors = []
        self.warnings = []

        # Defensive normalization: pin_info comes verbatim from the caller. A
        # non-string pin (None / int / nested list) would make the downstream
        # re.match raise "expected string or bytes-like object", which escapes
        # as an uncaught server error and drops the connection. Coerce/reject
        # up front so the caller gets a structured, fixable error instead.
        for config in pin_configs:
            if not isinstance(config.ip, str):
                self.errors.append(ValidationError(
                    code="INVALID_IP_TYPE",
                    message=f"IP must be a string, got {type(config.ip).__name__}: {config.ip!r}",
                    suggestion="Each pin_info entry needs a string 'ip' (e.g. \"GPIO\").",
                ))
                config.ip = str(config.ip) if config.ip is not None else ""
            clean_pins = []
            for pin in config.pins:
                if isinstance(pin, str):
                    clean_pins.append(pin)
                else:
                    self.errors.append(ValidationError(
                        code="INVALID_PIN_TYPE",
                        message=f"Pin must be a string, got {type(pin).__name__}: {pin!r}",
                        suggestion="Every entry in 'pins' must be a string like \"P3_12\".",
                    ))
            config.pins = clean_pins

        if not self.device_data:
            self.warnings.append(ValidationError(
                code="DEVICE_DATA_MISSING",
                message=f"No device data for {self.soc}: pins and IPs cannot be "
                        "checked against the part",
                severity="warning",
                suggestion="Pass a full part number (for example MCXN947VDFT)"
            ))

        # Validate each pin configuration
        for config in pin_configs:
            # Validate IP is supported
            self.validate_ip_supported(config.ip)

            # Validate each pin
            for pin in config.pins:
                if self.device_data:
                    self.validate_pin_exists(pin)
                else:
                    self.validate_pin_format(pin)

        # Validate no conflicts
        self.validate_pin_conflicts(pin_configs)

        # Apply family-specific rules
        self.validate_family_specific_rules(pin_configs)

        # Combine errors and warnings
        all_issues = self.errors + self.warnings

        return len(self.errors) == 0, all_issues

    def get_summary(self) -> Dict[str, Any]:
        """Get validation summary."""
        return {
            "soc": self.soc,
            "family": self.family.value,
            "device_loaded": self.device_data is not None,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
        }


def load_pin_configs(pins_file: Path) -> List[PinInfo]:
    """Load pin configurations from JSON file."""
    with open(pins_file, 'r') as f:
        data = json.load(f)

    if not isinstance(data, list):
        raise ValueError("Pin configuration must be a JSON array")

    configs = []
    for item in data:
        config = PinInfo(
            ip=item.get("ip", ""),
            pins=item.get("pins", []),
            signal=item.get("signal"),
            options=item.get("options", {})
        )
        configs.append(config)

    return configs


def main():
    parser = argparse.ArgumentParser(
        description="SDK Family-Aware Pin Configuration Validator"
    )
    parser.add_argument(
        "--soc", "-s",
        required=True,
        help="SoC part number (e.g., MCXA153VLH)"
    )
    parser.add_argument(
        "--pins-file", "-p",
        required=True,
        help="Path to JSON file containing pin configuration"
    )
    parser.add_argument(
        "--device-dir", "-d",
        help="Directory containing device JSON files"
    )
    parser.add_argument(
        "--verbose", "-v",
        action="store_true",
        help="Verbose output"
    )

    args = parser.parse_args()

    # Load pin configurations
    pins_file = Path(args.pins_file)
    if not pins_file.exists():
        print(f"ERROR: Pins file not found: {pins_file}")
        return 1

    try:
        pin_configs = load_pin_configs(pins_file)
    except Exception as e:
        print(f"ERROR: Failed to load pin configurations: {e}")
        return 1

    # Create validator
    devices_dir = Path(args.device_dir) if args.device_dir else None
    validator = PinValidator(args.soc, devices_dir)

    if args.verbose:
        print(f"Validating pins for SoC: {args.soc}")
        print(f"Detected family: {validator.family.value}")
        print(f"Device data loaded: {validator.device_data is not None}")
        print(f"Pin configurations: {len(pin_configs)}")
        print()

    # Run validation
    is_valid, issues = validator.validate(pin_configs)

    # Print results
    if issues:
        for issue in issues:
            prefix = "ERROR" if issue.severity == "error" else "WARN"
            print(f"[{prefix}] {issue.code}: {issue.message}")
            if issue.suggestion:
                print(f"       Suggestion: {issue.suggestion}")
    else:
        print("OK: all validations passed")

    if args.verbose:
        print()
        summary = validator.get_summary()
        print("Summary:")
        for key, value in summary.items():
            print(f"  {key}: {value}")

    return 0 if is_valid else 1


if __name__ == "__main__":
    sys.exit(main())
