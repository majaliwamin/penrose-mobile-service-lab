"""Connectivity settings with conservative defaults and bounded overrides."""

from __future__ import annotations

import os
from dataclasses import asdict, dataclass

from .validation import (
    ConnectivityValidationError,
    validate_executable_path,
    validate_port,
)

CONNECTIVITY_DEFAULTS = {
    "tcpip_port": 5555,
    "discovery_timeout_seconds": 12,
    "connect_timeout_seconds": 12,
    "pair_timeout_seconds": 20,
    "max_attempts_per_minute": 8,
    "adb_path": "",
    "fastboot_path": "",
}

_BOUNDS = {
    "tcpip_port": (1024, 65535),
    "discovery_timeout_seconds": (3, 60),
    "connect_timeout_seconds": (3, 60),
    "pair_timeout_seconds": (5, 90),
    "max_attempts_per_minute": (1, 60),
}

_PATH_KEYS = {"adb_path", "fastboot_path"}


@dataclass
class ConnectivityConfig:
    tcpip_port: int = 5555
    discovery_timeout_seconds: int = 12
    connect_timeout_seconds: int = 12
    pair_timeout_seconds: int = 20
    max_attempts_per_minute: int = 8
    adb_path: str = ""
    fastboot_path: str = ""

    @classmethod
    def from_mapping(cls, values=None):
        values = values or {}
        result = {}
        for key, default in CONNECTIVITY_DEFAULTS.items():
            raw = values.get(key, default)
            if key in _PATH_KEYS:
                try:
                    result[key] = validate_executable_path(raw)
                except ConnectivityValidationError:
                    result[key] = default
                continue
            try:
                parsed = type(default)(raw)
            except (TypeError, ValueError):
                parsed = default
            low, high = _BOUNDS[key]
            result[key] = parsed if low <= parsed <= high else default
        return cls(**result)

    @classmethod
    def load(cls, environ=None, stored=None):
        environ = environ if environ is not None else os.environ
        values = dict(stored or {})
        for key in CONNECTIVITY_DEFAULTS:
            env_key = "PENROSE_CONNECT_" + key.upper()
            if env_key in environ:
                values[key] = environ[env_key]
        return cls.from_mapping(values)

    def to_dict(self):
        return asdict(self)

    def tool_paths(self):
        """Map command names to explicit local overrides."""
        return {"adb": self.adb_path, "fastboot": self.fastboot_path}

    def validated_tcpip_port(self, value=None):
        return validate_port(
            self.tcpip_port if value is None else value,
            minimum=_BOUNDS["tcpip_port"][0],
        )


def validate_setting(key, value):
    if key in _PATH_KEYS:
        return validate_executable_path(value)
    if key not in _BOUNDS:
        raise ConnectivityValidationError(f"unknown setting: {key}")
    default = CONNECTIVITY_DEFAULTS[key]
    try:
        parsed = type(default)(value)
    except (TypeError, ValueError) as exc:
        raise ConnectivityValidationError(f"{key} must be an integer") from exc
    low, high = _BOUNDS[key]
    if not low <= parsed <= high:
        raise ConnectivityValidationError(f"{key} must be between {low} and {high}")
    return parsed


__all__ = [
    "CONNECTIVITY_DEFAULTS",
    "ConnectivityConfig",
    "validate_setting",
]
