"""Read-only Windows Plug-and-Play discovery for Android/phone USB devices.

This supplements ADB/Fastboot enumeration: Windows may see a phone over USB
before ADB is authorised or even installed. The fixed PowerShell query is
executed without a shell and contains no user-controlled input.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess

from app.services.diagnostics.redaction import mask_identifier, redact_text

from .device_identity import classify_usb_identity
from .pnp_problem_codes import interpret_problem_code

_ANDROID_HINTS = (
    "android", "adb", "mtp", "samsung", "xiaomi", "redmi", "oppo",
    "vivo", "oneplus", "motorola", "huawei", "honor", "tecno", "infinix",
    "google", "pixel", "vid_18d1", "vid_04e8", "vid_2717",
    "vid_22d9", "vid_2a70", "vid_12d1", "vid_0e8d", "vid_22b8",
    "vid_0fce", "vid_05c6", "apple", "iphone", "vid_05ac",
    "vid_19d2", "vid_2cb7",
)
_POWERSHELL_QUERY = (
    "$devices = Get-PnpDevice -PresentOnly; "
    "$rows = foreach ($d in $devices) { "
    "$p = Get-PnpDeviceProperty -InstanceId $d.InstanceId "
    "-KeyName 'DEVPKEY_Device_ProblemCode' -ErrorAction SilentlyContinue; "
    "$code = if ($null -ne $p) { $p.Data } else { 0 }; "
    "[pscustomobject]@{ Class=$d.Class; FriendlyName=$d.FriendlyName; "
    "InstanceId=$d.InstanceId; Status=$d.Status; ProblemCode=$code } "
    "}; $rows | ConvertTo-Json -Compress"
)


def _bounded(value, limit=180):
    text = redact_text(str(value or "")).strip()
    return text[:limit - 3] + "..." if len(text) > limit else text


def _looks_like_phone(item):
    instance_id = str(item.get("InstanceId") or "").lower()
    device_class = str(item.get("Class") or "").lower()
    # Do not mistake an Android Bluetooth/network device for a USB attachment.
    usb_attached = "usb\\" in instance_id or device_class in {
        "usb", "androidusbdevice", "wpd",
    }
    searchable = " ".join(
        str(item.get(key) or "")
        for key in ("Class", "FriendlyName", "InstanceId")
    ).lower()
    return usb_attached and any(hint in searchable for hint in _ANDROID_HINTS)


def parse_pnp_devices(output):
    """Parse PowerShell JSON and return only likely phone/Android USB rows."""
    if not output or not str(output).strip():
        return []
    try:
        decoded = json.loads(output)
    except (TypeError, ValueError):
        return []
    rows = decoded if isinstance(decoded, list) else [decoded]
    devices = []
    for row in rows:
        if not isinstance(row, dict) or not _looks_like_phone(row):
            continue
        instance_id = str(row.get("InstanceId") or "")
        friendly_name = row.get("FriendlyName") or "Android/phone USB device"
        device_class = row.get("Class") or "unknown"
        identity = classify_usb_identity(instance_id, friendly_name, device_class)
        problem = interpret_problem_code(row.get("ProblemCode", 0))
        devices.append({
            "name": _bounded(friendly_name, 100),
            "class": _bounded(device_class, 40),
            "status": _bounded(row.get("Status") or "unknown", 40).lower(),
            "problem": problem,
            "instance_id_masked": mask_identifier(instance_id) if instance_id else "",
            "identification": identity,
        })
    return devices


def assess_windows_usb(*, platform_name=None, runner=None, timeout=8):
    """Return masked Windows PnP evidence; never changes drivers or devices."""
    current_platform = platform_name if platform_name is not None else os.name
    if current_platform != "nt":
        return {
            "supported": False,
            "status": "unsupported",
            "detail": "Windows Plug-and-Play enumeration is available only on Windows.",
            "count": 0,
            "devices": [],
        }

    executable = shutil.which("powershell.exe") or shutil.which("pwsh.exe")
    if not executable:
        return {
            "supported": True,
            "status": "unavailable",
            "detail": "PowerShell was not found; Windows USB enumeration could not run.",
            "count": 0,
            "devices": [],
        }

    invoke = runner or subprocess.run
    try:
        result = invoke(
            [executable, "-NoProfile", "-NonInteractive", "-Command", _POWERSHELL_QUERY],
            capture_output=True,
            text=True,
            errors="replace",
            timeout=timeout,
            shell=False,
            check=False,
        )
    except (OSError, subprocess.SubprocessError, TimeoutError) as exc:
        return {
            "supported": True,
            "status": "error",
            "detail": f"Windows USB enumeration failed: {type(exc).__name__}.",
            "count": 0,
            "devices": [],
        }

    if result.returncode:
        return {
            "supported": True,
            "status": "error",
            "detail": _bounded(result.stderr or "PowerShell PnP query failed."),
            "count": 0,
            "devices": [],
        }

    devices = parse_pnp_devices(result.stdout)
    return {
        "supported": True,
        "status": "detected" if devices else "no_matching_devices",
        "detail": (
            "Windows reports one or more likely Android/phone USB devices."
            if devices else
            "Windows PnP query succeeded but found no devices matching Android/phone identifiers."
        ),
        "count": len(devices),
        "devices": devices[:30],
    }


__all__ = ["assess_windows_usb", "parse_pnp_devices"]
