"""Read-only USB detection diagnostics for connected Android devices.

The Connectivity tab uses this module to explain why no endpoint is visible.
It never modifies a device, starts a connection or runs a shell. Raw ADB and
Fastboot output is treated as untrusted text: serials are masked before display
and every emitted string passes through the conservative redaction helpers.
"""

from __future__ import annotations

from datetime import UTC, datetime

from app.services.diagnostics.redaction import mask_identifier, redact_text

from .connection_analysis import analyze_usb_connection
from .manufacturer_guidance import manufacturer_guidance
from .windows_usb import assess_windows_usb

STATE_ALIASES = {
    "device": "ready",
    "unauthorized": "unauthorized",
    "offline": "offline",
    "recovery": "recovery",
    "sideload": "sideload",
    "fastboot": "fastboot_mode",
    "no permissions": "permission_denied",
}

SUMMARY_DETAIL = {
    "no_devices": "No Android device was reported by this tool.",
    "ready": "At least one device is ready for diagnostics.",
    "unauthorized": "A device is visible but ADB authorisation has not been accepted.",
    "offline": "A device is visible but ADB cannot communicate with it.",
    "permission_denied": "The local user cannot access the USB device.",
    "recovery": "A device is visible in Android recovery mode.",
    "sideload": "A device is visible in ADB sideload mode.",
    "fastboot_mode": "A device is visible in Fastboot mode.",
    "mixed": "More than one ADB state was observed; see the device rows below.",
    "error": "The detection command failed on this machine.",
}


def _bounded(text, limit=240):
    """Return a bounded, redacted evidence string."""
    value = redact_text(text).strip()
    return value[: limit - 3] + "..." if len(value) > limit else value


def _state(value):
    """Normalise an ADB state token into a stable UI summary value."""
    text = " ".join(str(value or "").strip().lower().split())
    if text == "no permissions" or "permission" in text and "no" in text:
        return "permission_denied"
    return STATE_ALIASES.get(text, text or "unknown")


def _guidance(adb_summary, fastboot_summary):
    """Return actionable, non-destructive steps for the observed state."""
    steps = []
    if adb_summary == "unauthorized":
        steps.append(
            "Unlock the device screen and accept the 'Allow USB debugging?' prompt, "
            "then select Refresh devices."
        )
    elif adb_summary == "permission_denied":
        steps.append(
            "Install the OEM ADB/USB driver for this phone, reconnect it, and run the "
            "check again. On advanced Windows setups a WinUSB driver may be required."
        )
    elif adb_summary == "offline":
        steps.append(
            "Reconnect the cable, wake and unlock the device, then re-authorise USB "
            "debugging. Restart the local ADB server if the state persists."
        )
    elif adb_summary == "error":
        steps.append(
            "Check Toolchain diagnostics below. A configured but missing ADB file is "
            "authoritative; correct the path in Connectivity settings."
        )
    elif adb_summary in {"no_devices", "unknown"}:
        steps.append(
            "Use a data-capable cable, set the phone's USB mode to File Transfer (MTP), "
            "unlock it, and enable USB debugging in Developer options."
        )
    elif adb_summary == "ready":
        steps.append("ADB is ready; select Refresh devices to populate the endpoint list.")
    else:
        steps.append(
            "The device is visible to ADB in a non-standard mode; only read-only "
            "diagnostics are available until it is back in ADB device mode."
        )

    if fastboot_summary == "ready" and adb_summary not in {"ready", "unauthorized"}:
        steps.append(
            "Fastboot sees a device, so it may be in bootloader mode. ADB shell "
            "diagnostics are not available there; exit bootloader mode for normal ADB use."
        )
    elif fastboot_summary == "error":
        steps.append("Fastboot failed to run; verify its configured path in Toolchain diagnostics.")

    steps.append(
        "Connect the device to the same machine that runs this loopback server "
        "(127.0.0.1:8765). A phone attached to another computer is not visible here."
    )
    return steps


def _adb_observations(result):
    """Parse one ``adb devices -l`` result into redacted device rows."""
    devices = []
    serials = []
    evidence = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of devices"):
            continue
        if "daemon started" in line.lower():
            continue
        parts = line.split()
        if len(parts) < 2:
            continue
        serial = parts[0]
        raw_state = parts[1]
        if raw_state.lower() == "no" and len(parts) > 2 and parts[2].lower() == "permissions":
            raw_state = "no permissions"
        if "*" in serial:
            continue
        state = _state(raw_state)
        properties = {}
        for token in parts[2:]:
            if ":" not in token:
                continue
            key, value = token.split(":", 1)
            if key in {"model", "product", "device", "transport_id"}:
                properties[key] = _bounded(value, 80)
        masked = mask_identifier(serial)
        devices.append({
            "serial_masked": masked,
            "state": state,
            "properties": properties,
        })
        serials.append(serial)
        evidence.append(_bounded(line.replace(serial, masked), 240))

    states = sorted({item["state"] for item in devices})
    if not states:
        summary = "error" if result.returncode else "no_devices"
    elif len(states) == 1:
        summary = states[0]
    else:
        summary = "mixed"
    return {
        "command": "adb devices -l",
        "status": "error" if result.returncode else "ok",
        "summary": summary,
        "detail": SUMMARY_DETAIL.get(summary, summary),
        "count": len(devices),
        "devices": devices,
        "evidence": evidence[:12],
        "error": _bounded(result.stderr) if result.returncode else "",
    }


def _fastboot_observations(result):
    """Parse one ``fastboot devices`` result into redacted device rows."""
    devices = []
    evidence = []
    for raw_line in result.stdout.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("<") or "waiting for" in line.lower():
            continue
        serial = line.split()[0]
        masked = mask_identifier(serial)
        devices.append({"serial_masked": masked, "state": "ready"})
        evidence.append(_bounded(line.replace(serial, masked), 240))

    summary = "error" if result.returncode else ("ready" if devices else "no_devices")
    return {
        "command": "fastboot devices",
        "status": "error" if result.returncode else "ok",
        "summary": summary,
        "detail": SUMMARY_DETAIL.get(summary, summary),
        "count": len(devices),
        "devices": devices,
        "evidence": evidence[:12],
        "error": _bounded(result.stderr) if result.returncode else "",
    }


def assess_usb(runner, *, timeout=12):
    """Run the two read-only enumeration commands and return display-safe data."""
    adb = _adb_observations(
        runner.run("adb", ["devices", "-l"], timeout=timeout)
    )
    fastboot = _fastboot_observations(
        runner.run("fastboot", ["devices"], timeout=timeout)
    )
    physical_usb = assess_windows_usb(timeout=min(timeout, 8))
    guidance = _guidance(adb["summary"], fastboot["summary"])
    pnp_devices = physical_usb.get("devices", [])
    usb_manufacturer = next(
        (
            row.get("identification", {}).get("manufacturer")
            for row in pnp_devices
            if isinstance(row, dict)
            and isinstance(row.get("identification"), dict)
            and row["identification"].get("manufacturer")
        ),
        None,
    )
    adb_model = next(
        (
            row.get("properties", {}).get("model")
            for row in adb.get("devices", [])
            if isinstance(row, dict)
            and row.get("properties", {}).get("model")
        ),
        None,
    )
    oem_guidance = manufacturer_guidance(
        manufacturer=usb_manufacturer,
        model=adb_model,
        evidence="Windows USB vendor ID" if usb_manufacturer else "ADB model hint" if adb_model else None,
    )
    if physical_usb["status"] == "detected" and adb["summary"] in {"no_devices", "error"}:
        guidance.insert(
            0,
            "Windows sees a likely phone over USB, but ADB does not. Check USB mode, "
            "OEM ADB interface driver, USB debugging authorisation and cable data capability.",
        )
    elif physical_usb["status"] == "no_matching_devices" and adb["summary"] == "no_devices":
        guidance.insert(
            0,
            "Neither Windows Plug-and-Play nor ADB reports a likely Android device. "
            "Check Device Manager for an unknown device and try a known data-capable cable.",
        )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "adb": adb,
        "fastboot": fastboot,
        "physical_usb": physical_usb,
        "diagnosis": analyze_usb_connection({
            "adb": adb,
            "fastboot": fastboot,
            "physical_usb": physical_usb,
        }),
        "manufacturer_guidance": oem_guidance,
        "guidance": guidance,
        "safety": {
            "device_modification": "disabled",
            "auto_connect": "disabled",
            "serials": "masked",
            "shell": "not_used",
        },
    }


__all__ = ["assess_usb"]
