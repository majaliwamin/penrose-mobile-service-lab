"""Windows Configuration Manager problem-code interpretation.

Codes are host-side observations only. They do not establish the root cause
and never trigger driver changes or device actions.
"""
from __future__ import annotations

PROBLEM_CODES = {
    1: ("device_not_configured", "Windows has not configured this device correctly."),
    10: ("device_cannot_start", "Windows reports that the device cannot start."),
    12: ("resource_conflict", "Windows reports insufficient resources for this device."),
    14: ("restart_required", "Windows reports that the computer must be restarted for this device."),
    18: ("driver_reinstall_requested", "Windows reports that the device driver should be reinstalled."),
    19: ("registry_configuration_error", "Windows reports a device configuration problem in the registry."),
    22: ("device_disabled", "Windows reports that this device is disabled."),
    24: ("device_not_present_or_working", "Windows reports that the device is not present or is not working correctly."),
    28: ("driver_not_installed", "Windows reports that no driver is installed for this device."),
    31: ("driver_load_failure", "Windows reports that Windows cannot load the required driver."),
    32: ("driver_service_disabled", "Windows reports that the driver service is disabled."),
    37: ("driver_initialization_failure", "Windows reports that the driver could not be initialized."),
    39: ("driver_missing_or_corrupt", "Windows reports that the driver is missing or corrupt."),
    43: ("device_reported_failure", "Windows reports that the device itself reported a problem."),
    45: ("device_not_connected", "Windows reports that the device is not currently connected."),
    52: ("driver_signature_problem", "Windows cannot verify the digital signature of a driver."),
}


def interpret_problem_code(value):
    """Return a safe, stable interpretation for a numeric PnP problem code."""
    try:
        code = int(value)
    except (TypeError, ValueError):
        return {"code": None, "category": "unknown", "detail": None, "has_problem": False}
    if code <= 0:
        return {"code": 0, "category": "none", "detail": None, "has_problem": False}
    category, detail = PROBLEM_CODES.get(
        code, ("windows_pnp_problem", "Windows reports a Plug-and-Play problem; inspect Device Manager for details.")
    )
    return {"code": code, "category": category, "detail": detail, "has_problem": True}


__all__ = ["interpret_problem_code"]
