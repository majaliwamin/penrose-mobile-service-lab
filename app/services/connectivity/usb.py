"""USB ADB and Fastboot enumeration with multiple simultaneous devices."""

from __future__ import annotations

from app.engines.android_diagnostics.engine import is_valid_serial
from app.services.diagnostics.adapters import SafeCommandRunner

from .models import DeviceEndpoint
from .validation import (
    ConnectivityValidationError,
    mask_endpoint,
    normalize_state,
    redact_mapping,
    validate_endpoint,
)

PLACEHOLDER_SERIALS = {"????????", "0123456789ABCDEF"}


def _network_serial(value):
    """Return a validated host:port when ADB reports a wireless endpoint."""
    if ":" not in str(value):
        return None
    try:
        return validate_endpoint(value)
    except ConnectivityValidationError:
        return None


def parse_adb_devices_l(output):
    """Parse ``adb devices -l`` into endpoint dictionaries.

    Unlike the legacy two-column parser this retains ``-l`` properties such as
    product/model/device/transport_id, which are useful for multi-port setups.
    Cables themselves are never represented as device identities.
    """
    endpoints = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of devices"):
            continue
        if "daemon started" in line.lower():
            continue
        parts = line.split()
        if len(parts) < 2 or "*" in parts[0] or not is_valid_serial(parts[0]):
            continue
        if parts[1].lower() == "no" and len(parts) > 2 and parts[2].lower() == "permissions":
            state = "no permissions"
            property_parts = parts[3:]
        else:
            state = parts[1]
            property_parts = parts[2:]
        properties = {}
        for token in property_parts:
            if ":" not in token:
                continue
            key, value = token.split(":", 1)
            if key and value:
                properties[key] = value
        endpoints.append({
            "serial": parts[0],
            "state": normalize_state(state),
            "raw_state": state.lower(),
            "properties": properties,
        })
    return endpoints


def parse_fastboot_devices(output):
    endpoints = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("<") or "waiting for" in line.lower():
            continue
        serial = line.split()[0]
        if is_valid_serial(serial):
            endpoints.append({"serial": serial, "state": "connected"})
    return endpoints


class USBTransport:
    def __init__(self, runner=None):
        self.runner = runner or SafeCommandRunner()

    def discover(self, timeout=12):
        endpoints, errors = [], []
        adb = self.runner.run("adb", ["devices", "-l"], timeout=timeout)
        if adb.ok:
            for item in parse_adb_devices_l(adb.stdout):
                notes = []
                network_endpoint = _network_serial(item["serial"])
                if item["serial"] in PLACEHOLDER_SERIALS:
                    notes.append("Placeholder ADB serial; not treated as a real device.")
                if item["state"] == "unauthorized":
                    notes.append("Approve USB debugging on the device.")
                elif item["state"] == "offline":
                    notes.append("Reconnect and unlock the device; ADB is offline.")
                elif item["state"] in {"recovery", "sideload"}:
                    notes.append("Recovery or sideload state; diagnostics are limited.")
                properties = redact_mapping(item["properties"]) | {
                    "adb_state": item["raw_state"]
                }
                if network_endpoint:
                    endpoints.append(DeviceEndpoint(
                        serial=network_endpoint,
                        transport="wifi_adb",
                        connection_state=item["state"],
                        endpoint=network_endpoint,
                        discovery_source="adb devices -l",
                        display_name=mask_endpoint(network_endpoint),
                        properties=properties,
                        capabilities={
                            "adb_shell": item["state"] == "authorized",
                            "fastboot": False,
                            "diagnostics": item["state"] == "authorized",
                        },
                        notes=notes + ["Wireless endpoint observed in ADB device list."],
                        limitations=[
                            ("Reachability is reported by the local ADB server; no extra "
                             "network probe is performed."),
                        ],
                        confidence="medium",
                    ))
                    continue
                endpoints.append(DeviceEndpoint(
                    serial=item["serial"],
                    transport="usb_adb",
                    connection_state=item["state"],
                    endpoint=item["serial"],
                    discovery_source="adb devices -l",
                    display_name=item["properties"].get("model") or item["serial"],
                    properties=properties,
                    capabilities={"adb_shell": item["state"] in {"authorized", "connected"},
                                  "fastboot": False, "diagnostics": item["state"] == "authorized"},
                    notes=notes,
                    limitations=["Cable brand and model are not exposed by ADB and are never inferred."],
                ))
        else:
            errors.append((adb.stderr or "ADB enumeration failed").strip())

        fastboot = self.runner.run("fastboot", ["devices"], timeout=timeout)
        if fastboot.ok:
            for item in parse_fastboot_devices(fastboot.stdout):
                endpoints.append(DeviceEndpoint(
                    serial=item["serial"],
                    transport="usb_fastboot",
                    connection_state="connected",
                    endpoint=item["serial"],
                    discovery_source="fastboot devices",
                    display_name=item["serial"],
                    properties={},
                    capabilities={"adb_shell": False, "fastboot": True, "diagnostics": True},
                    notes=["Fastboot mode exposes only allowlisted getvar reads."],
                    limitations=["Fastboot over Wi-Fi or Bluetooth is not supported."],
                ))
        else:
            errors.append((fastboot.stderr or "Fastboot enumeration failed").strip())
        return endpoints, errors


__all__ = [
    "PLACEHOLDER_SERIALS",
    "USBTransport",
    "parse_adb_devices_l",
    "parse_fastboot_devices",
]
