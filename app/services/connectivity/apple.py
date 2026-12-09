"""Read-only iPhone/iPad identification via libimobiledevice.

No pairing, trust reset, backup, file access, activation or device mutation is
performed. The provider only reads a currently trusted device's public product
metadata and never returns its UDID.
"""
from __future__ import annotations

import re
import subprocess

MAX_DEVICES = 20
MAX_VALUE = 100
UDID_PATTERN = re.compile(r"^(?:[0-9A-Fa-f]{24,40}|[0-9A-Fa-f]{8}-[0-9A-Fa-f]{16}|[0-9A-Fa-f]{8}(?:-[0-9A-Fa-f]{4}){3}-[0-9A-Fa-f]{12})$")

INFO_KEYS = (
    "ProductType",
    "ProductVersion",
    "BuildVersion",
    "ProductName",
    "HardwareModel",
    "CPUArchitecture",
    "DeviceClass",
)

# A small explicit catalogue. Unknown product identifiers stay unknown.
APPLE_MODELS = {
    "iPhone10,1": "iPhone 8", "iPhone10,4": "iPhone 8",
    "iPhone10,2": "iPhone 8 Plus", "iPhone10,5": "iPhone 8 Plus",
    "iPhone11,2": "iPhone XS", "iPhone11,4": "iPhone XS Max",
    "iPhone11,6": "iPhone XS Max", "iPhone11,8": "iPhone XR",
    "iPhone12,1": "iPhone 11", "iPhone12,3": "iPhone 11 Pro",
    "iPhone12,5": "iPhone 11 Pro Max",
    "iPhone13,1": "iPhone 12 mini", "iPhone13,2": "iPhone 12",
    "iPhone13,3": "iPhone 12 Pro", "iPhone13,4": "iPhone 12 Pro Max",
    "iPhone14,4": "iPhone 13 mini", "iPhone14,5": "iPhone 13",
    "iPhone14,2": "iPhone 13 Pro", "iPhone14,3": "iPhone 13 Pro Max",
    "iPhone14,7": "iPhone 14", "iPhone14,8": "iPhone 14 Plus",
    "iPhone15,2": "iPhone 14 Pro", "iPhone15,3": "iPhone 14 Pro Max",
    "iPhone15,4": "iPhone 15", "iPhone15,5": "iPhone 15 Plus",
    "iPhone16,1": "iPhone 15 Pro", "iPhone16,2": "iPhone 15 Pro Max",
    "iPhone17,3": "iPhone 16", "iPhone17,4": "iPhone 16 Plus",
    "iPhone17,1": "iPhone 16 Pro", "iPhone17,2": "iPhone 16 Pro Max",
    "iPad7,5": "iPad (6th generation)", "iPad7,6": "iPad (6th generation)",
    "iPad8,1": "iPad Pro 11-inch (1st generation)",
    "iPad8,2": "iPad Pro 11-inch (1st generation)",
    "iPad8,3": "iPad Pro 11-inch (1st generation)",
    "iPad8,4": "iPad Pro 11-inch (1st generation)",
}


def _clean(value):
    return "".join(char for char in str(value or "").strip() if char.isprintable())[:MAX_VALUE]


def _run(runner, executable, args, timeout):
    try:
        return runner.run(executable, args, timeout=timeout)
    except (OSError, subprocess.SubprocessError, TimeoutError):
        return None


def assess_apple_devices(runner, *, timeout=8):
    """Enumerate trusted Apple devices and read allowlisted product metadata."""
    resolver = getattr(runner, "resolve", None)
    if callable(resolver):
        executable, source, reason = resolver("idevice_id")
    else:
        executable = runner.locate("idevice_id") if hasattr(runner, "locate") else None
        source, reason = "path", ""
    if not executable or executable is True:
        return {
            "supported": True, "status": "tool_unavailable", "count": 0,
            "tool": "idevice_id", "source": source or "unavailable",
            "detail": reason or "Install libimobiledevice to enable detailed Apple device identification.",
            "devices": [],
            "limitations": ["USB vendor recognition remains available without libimobiledevice."],
        }

    listed = _run(runner, executable, ["-l"], timeout)
    if listed is None or getattr(listed, "returncode", 1) != 0:
        return {
            "supported": True, "status": "error", "count": 0,
            "tool": "idevice_id", "source": source or "path",
            "detail": "Apple device enumeration failed; no device changes were attempted.",
            "devices": [], "limitations": ["Existing trust/pairing is required; pairing is never initiated."],
        }

    identifiers = []
    for line in str(getattr(listed, "stdout", "") or "").splitlines():
        candidate = line.strip()
        if UDID_PATTERN.fullmatch(candidate) and candidate not in identifiers:
            identifiers.append(candidate)
    devices = []
    for udid in identifiers[:MAX_DEVICES]:
        info = {}
        errors = []
        for key in INFO_KEYS:
            result = _run(runner, executable.replace("idevice_id", "ideviceinfo"),
                          ["-u", udid, "-k", key], timeout)
            if result is None or getattr(result, "returncode", 1) != 0:
                errors.append(key)
                continue
            value = _clean(getattr(result, "stdout", ""))
            if value:
                info[key] = value
        product_type = info.get("ProductType", "")
        product_name = info.get("ProductName", "")
        device_class = info.get("DeviceClass", "")
        is_phone_or_tablet = (
            product_type.startswith(("iPhone", "iPad"))
            or product_name in {"iPhone", "iPad"}
            or device_class in {"iPhone", "iPad"}
        )
        if not is_phone_or_tablet:
            continue
        devices.append({
            "manufacturer": "Apple",
            "device_class": device_class or ("iPhone" if product_type.startswith("iPhone") else "iPad"),
            "product_type": product_type or None,
            "model": APPLE_MODELS.get(product_type),
            "model_status": "mapped" if product_type in APPLE_MODELS else "unknown_product_type",
            "product_name": product_name or None,
            "ios_version": info.get("ProductVersion"),
            "build_version": info.get("BuildVersion"),
            "hardware_model": info.get("HardwareModel"),
            "cpu_architecture": info.get("CPUArchitecture"),
            "connection_state": "trusted_metadata_read" if not errors else "partially_identified",
            "metadata_fields_unavailable": errors,
            "identity_confidence": "high" if product_type else "limited",
            "identifier": "[REDACTED]",
            "read_only": True,
        })
    return {
        "supported": True,
        "status": "detected" if devices else "no_trusted_devices",
        "count": len(devices),
        "tool": "libimobiledevice",
        "source": source or "path",
        "detail": (
            "Read-only product metadata was collected from trusted Apple devices."
            if devices else
            "No trusted iPhone or iPad was returned by libimobiledevice."
        ),
        "devices": devices,
        "limitations": [
            "A device must already trust this computer; this provider never initiates pairing.",
            "Recovery and DFU detection, activation state and full model mapping are not included.",
            "Unknown Apple product identifiers are reported without guessing a marketing model.",
            "Only allowlisted product metadata is queried; UDIDs are not returned or logged.",
        ],
    }


__all__ = ["APPLE_MODELS", "INFO_KEYS", "assess_apple_devices"]
