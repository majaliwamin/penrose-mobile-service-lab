"""Configurable diagnostic thresholds and module definitions.

Defaults are conservative triage thresholds, not device specifications. Every
rule that uses a threshold reports the exact threshold in its evidence.
"""

import os
from dataclasses import asdict, dataclass

DEFAULT_THRESHOLDS = {
    "battery_temperature_warning_c": 45.0,
    "battery_temperature_critical_c": 60.0,
    "battery_voltage_low_mv": 3400.0,
    "battery_voltage_high_mv": 4500.0,
    "battery_level_low_percent": 15,
    "cpu_temperature_warning_c": 70.0,
    "cpu_temperature_critical_c": 85.0,
    "cpu_utilisation_warning_percent": 80.0,
    "memory_utilisation_warning_percent": 85.0,
    "thermal_throttle_cpu_warning_percent": 70.0,
    "storage_error_warning_count": 3,
    "app_crash_warning_count": 3,
    "camera_failure_warning_count": 3,
    "charging_disconnect_warning_count": 3,
    "log_repeat_warning_count": 5,
    "logcat_lines": 150,
}

DIAGNOSTIC_MODULES = {
    "device_identification": "Device identification and provenance",
    "battery": "Battery diagnostics",
    "storage": "Storage diagnostics",
    "cpu_performance": "CPU and performance diagnostics",
    "thermal": "Thermal diagnostics",
    "connectivity": "Connectivity diagnostics",
    "display_touch": "Display and touch (guided)",
    "audio": "Audio (guided, consent-gated)",
    "camera": "Camera (guided)",
    "sensors": "Sensor diagnostics",
    "log_intelligence": "System log intelligence",
}


@dataclass
class DiagnosticThresholds:
    battery_temperature_warning_c: float = 45.0
    battery_temperature_critical_c: float = 60.0
    battery_voltage_low_mv: float = 3400.0
    battery_voltage_high_mv: float = 4500.0
    battery_level_low_percent: int = 15
    cpu_temperature_warning_c: float = 70.0
    cpu_temperature_critical_c: float = 85.0
    cpu_utilisation_warning_percent: float = 80.0
    memory_utilisation_warning_percent: float = 85.0
    thermal_throttle_cpu_warning_percent: float = 70.0
    storage_error_warning_count: int = 3
    app_crash_warning_count: int = 3
    camera_failure_warning_count: int = 3
    charging_disconnect_warning_count: int = 3
    log_repeat_warning_count: int = 5
    logcat_lines: int = 150

    @classmethod
    def from_mapping(cls, values=None):
        values = values or {}
        result = {}
        for key, default in DEFAULT_THRESHOLDS.items():
            raw = values.get(key, default)
            try:
                result[key] = type(default)(raw)
            except (TypeError, ValueError):
                result[key] = default
        return cls(**result)

    @classmethod
    def load(cls, environ=None, stored=None):
        environ = environ if environ is not None else os.environ
        values = dict(stored or {})
        for key in DEFAULT_THRESHOLDS:
            env_key = "PENROSE_DIAG_" + key.upper()
            if env_key in environ:
                values[key] = environ[env_key]
        return cls.from_mapping(values)

    def to_dict(self):
        return asdict(self)


__all__ = ["DEFAULT_THRESHOLDS", "DIAGNOSTIC_MODULES", "DiagnosticThresholds"]
