"""Read-only Android diagnostics for the Penrose Mobile Service Lab."""

from .commands import CommandResult, CommandRunner
from .engine import (
    AndroidDiagnosticEngine,
    chipset_hint,
    is_valid_serial,
    normalise_log_limit,
    parse_battery,
    parse_properties,
)
from .models import (
    AndroidDeviceSnapshot,
    DiagnosticFinding,
    DiagnosticReport,
)

__all__ = [
    "AndroidDeviceSnapshot",
    "AndroidDiagnosticEngine",
    "CommandResult",
    "CommandRunner",
    "DiagnosticFinding",
    "DiagnosticReport",
    "chipset_hint",
    "is_valid_serial",
    "normalise_log_limit",
    "parse_battery",
    "parse_properties",
]
