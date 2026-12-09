"""Deterministic, read-only classification of Android USB/ADB detection failures."""

from __future__ import annotations


def analyze_usb_connection(report):
    """Classify observed USB/ADB evidence without probing or changing a device.

    The function deliberately distinguishes what the host observed from what
    cannot be inferred. It never recommends driver installation automatically.
    """
    report = report if isinstance(report, dict) else {}
    adb = report.get("adb") if isinstance(report.get("adb"), dict) else {}
    fastboot = report.get("fastboot") if isinstance(report.get("fastboot"), dict) else {}
    physical = report.get("physical_usb") if isinstance(report.get("physical_usb"), dict) else {}
    adb_state = str(adb.get("summary") or "unknown").lower()
    fastboot_state = str(fastboot.get("summary") or "unknown").lower()
    physical_state = str(physical.get("status") or "unknown").lower()
    rows = physical.get("devices") if isinstance(physical.get("devices"), list) else []

    pnp_problem = [
        row for row in rows
        if isinstance(row, dict)
        and (
            str(row.get("status") or "").lower() not in {"ok", "unknown", ""}
            or bool((row.get("problem") or {}).get("has_problem"))
        )
    ]
    problem_codes = sorted({
        (row.get("problem") or {}).get("code")
        for row in pnp_problem
        if isinstance(row.get("problem"), dict)
        and isinstance((row.get("problem") or {}).get("code"), int)
        and (row.get("problem") or {}).get("code") > 0
    })
    mtp_rows = [
        row for row in rows
        if isinstance(row, dict)
        and any(token in str(row.get("name") or "").lower() for token in ("mtp", "portable device", "wpd"))
    ]

    if pnp_problem:
        code, severity = "windows_pnp_device_error", "warning"
        title = "Windows reports a USB device problem"
        problem_details = [
            (row.get("problem") or {}).get("detail")
            for row in pnp_problem
            if isinstance(row.get("problem"), dict)
            and (row.get("problem") or {}).get("detail")
        ]
        cause = (
            "; ".join(dict.fromkeys(problem_details))
            if problem_details else
            "Windows Plug-and-Play returned a non-OK status for a likely phone/Android device."
        )
        actions = [
            "Open Device Manager, open the affected phone/Android USB entry, and compare its General-tab status with the reported problem code.",
            "Use the exact model and Windows version to consult the manufacturer's official driver/support guidance; do not change drivers automatically.",
            "If Windows reports a cable or device communication fault, test a known data cable and direct USB port before considering driver changes.",
        ]
    elif adb_state == "unauthorized":
        code, severity = "adb_authorization_required", "action"
        title = "Phone detected; ADB authorization is pending"
        cause = "ADB lists the device but the phone has not authorized this computer."
        actions = [
            "Unlock the phone and accept the USB debugging authorization prompt.",
            "If no prompt appears, use the phone's Developer options to revoke USB debugging authorizations, reconnect, and approve this computer again.",
        ]
    elif adb_state == "offline":
        code, severity = "adb_transport_offline", "warning"
        title = "ADB sees the phone but cannot communicate"
        cause = "The ADB endpoint is listed as offline; this is not the same as a missing USB device."
        actions = [
            "Wake and unlock the phone, reconnect the data cable, and wait for Android to finish initializing.",
            "Refresh the device list; if it remains offline, restart only the local ADB server and retry.",
        ]
    elif adb_state == "permission_denied":
        code, severity = "host_usb_permission_denied", "warning"
        title = "The computer cannot access the USB interface"
        cause = "ADB reported a local USB permission error."
        actions = [
            "On Linux, check the distribution's documented udev rules and the current user's USB-device permissions.",
            "On Windows, inspect the Android ADB interface in Device Manager and verify the OEM driver.",
        ]
    elif adb_state == "ready":
        code, severity = "adb_ready", "success"
        title = "ADB connection is ready"
        cause = "At least one authorized ADB endpoint is available."
        actions = ["Select the authorized device and run the required read-only diagnostics."]
    elif fastboot_state == "ready" and adb_state in {"no_devices", "unknown"}:
        code, severity = "fastboot_mode_only", "info"
        title = "Device is visible in Fastboot, not Android ADB"
        cause = "Fastboot enumerates a device while ADB does not."
        actions = [
            "The phone is likely in bootloader/Fastboot mode; Android ADB diagnostics are unavailable in this state.",
            "Use the phone's normal on-device exit/restart controls when appropriate; this tool will not issue reboot or flashing commands.",
        ]
    elif physical_state == "detected" and adb_state in {"no_devices", "error"} and mtp_rows:
        code, severity = "mtp_without_adb_interface", "warning"
        title = "Windows sees the phone in MTP mode, but ADB does not"
        cause = "A portable/MTP device is present, but no ADB endpoint is reported."
        actions = [
            "Set the phone's USB preference to File Transfer if needed, then enable USB debugging in Developer options.",
            "Install or repair the manufacturer's ADB interface driver using its official instructions; MTP visibility alone does not prove the ADB driver is installed.",
            "Reconnect, unlock the phone, and accept the USB debugging prompt.",
        ]
    elif physical_state == "detected" and adb_state in {"no_devices", "error"}:
        code, severity = "usb_present_adb_missing", "warning"
        title = "USB phone detected by Windows; ADB interface is missing"
        cause = "Windows Plug-and-Play sees a likely phone, but ADB does not enumerate it."
        actions = [
            "Check the phone's USB mode and enable USB debugging in Developer options.",
            "Inspect Device Manager for an unknown Android/ADB interface or driver error.",
            "Verify the official OEM ADB driver and use a known data-capable cable and direct USB port.",
        ]
    elif physical_state == "no_matching_devices" and adb_state == "no_devices":
        code, severity = "no_usb_phone_detected", "warning"
        title = "No phone detected by Windows PnP or ADB"
        cause = "Neither host-side check found a likely Android/phone USB device."
        actions = [
            "Try a known data-capable USB cable and a direct computer USB port.",
            "Unlock the phone and select File Transfer (MTP) in its USB notification.",
            "Check Device Manager for an unknown USB device; test another port or computer to isolate cable versus host issues.",
        ]
    elif adb_state == "error":
        code, severity = "adb_tool_or_server_error", "warning"
        title = "ADB detection could not complete"
        cause = "The ADB enumeration command failed; this alone does not prove a phone or driver failure."
        actions = [
            "Check Toolchain diagnostics for the configured ADB path and version.",
            "Confirm the local ADB server can start, then retry device discovery.",
        ]
    else:
        code, severity = "insufficient_connection_evidence", "info"
        title = "Connection state needs another detection pass"
        cause = "The available USB, ADB and Fastboot observations do not establish one specific failure."
        actions = [
            "Refresh USB detection with the phone unlocked and connected directly to this computer.",
            "Review the individual ADB, Fastboot and Windows PnP evidence before changing drivers or device settings.",
        ]

    return {
        "code": code,
        "severity": severity,
        "title": title,
        "cause": cause,
        "actions": actions,
        "evidence": {
            "adb": adb_state,
            "fastboot": fastboot_state,
            "windows_pnp": physical_state,
            "pnp_problem_count": len(pnp_problem),
            "pnp_problem_codes": problem_codes,
            "mtp_like_count": len(mtp_rows),
        },
        "read_only": True,
    }


__all__ = ["analyze_usb_connection"]
