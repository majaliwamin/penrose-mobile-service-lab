"""Rule-based, read-only Android USB/ADB transport failure analysis.

Consumes the existing sanitised USB and toolchain snapshots. It does not
execute additional device commands, inspect private identifiers, or change
Windows drivers, device settings, or connection state.
"""
from __future__ import annotations

from datetime import UTC, datetime


def analyze_transport(usb: dict, tools: list[dict]) -> dict:
    """Explain likely transport failure points using only existing scan evidence."""
    usb = usb if isinstance(usb, dict) else {}
    adb = usb.get("adb") or {}
    fastboot = usb.get("fastboot") or {}
    physical = usb.get("physical_usb") or {}
    tool_map = {
        str(item.get("name")): item for item in tools
        if isinstance(item, dict) and item.get("name")
    }
    adb_tool = tool_map.get("adb", {})
    fastboot_tool = tool_map.get("fastboot", {})
    adb_state = str(adb.get("summary") or "unknown")
    fastboot_state = str(fastboot.get("summary") or "unknown")
    physical_state = str(physical.get("status") or "unknown")
    pnp_rows = physical.get("devices") or []
    modes = {
        str((row.get("identification") or {}).get("usb_mode") or "")
        for row in pnp_rows if isinstance(row, dict)
    }
    findings = []

    def add(code, severity, title, explanation, actions, evidence):
        findings.append({
            "code": code, "severity": severity, "title": title,
            "explanation": explanation, "recommended_checks": actions,
            "evidence": evidence,
        })

    if adb_tool.get("status") != "available":
        add(
            "adb_tool_unavailable", "high", "ADB platform-tools unavailable",
            "The computer cannot resolve a usable ADB executable, so Android ADB discovery cannot work.",
            ["Install Android SDK Platform-Tools from the official Android developer source.",
             "Set the ADB executable path in Connectivity settings or add its folder to PATH.",
             "Run the read-only Toolchain check again."],
            ["ADB tool status: unavailable"],
        )
    elif adb_state == "unauthorized":
        add(
            "adb_unauthorized", "high", "ADB authorisation is pending",
            "ADB can see the handset, but this computer has not been authorised by it.",
            ["Unlock the handset and accept its USB debugging authorisation prompt.",
             "Confirm the displayed computer authorisation before refreshing."],
            ["ADB reports an unauthorized device"],
        )
    elif adb_state == "offline":
        add(
            "adb_offline", "high", "ADB transport is offline",
            "The ADB server lists the handset but cannot currently communicate with it.",
            ["Unlock and wake the handset; reconnect the data cable.",
             "Check that USB debugging remains enabled.",
             "If the state persists, restart the local ADB server manually and refresh."],
            ["ADB reports an offline device"],
        )
    elif physical_state == "detected" and adb_state in {"no_devices", "error"}:
        add(
            "usb_seen_adb_missing", "high", "Windows sees USB, but ADB does not",
            "Plug-and-Play reports a likely phone while ADB has no usable device row. The failure is likely between the phone's USB interface, Windows driver binding, USB mode, and ADB debugging configuration.",
            ["Unlock the phone and select File Transfer (MTP) or an available data mode.",
             "Check Device Manager for an Android ADB Interface or an unknown device with a warning icon.",
             "Install or repair the handset manufacturer's signed USB/ADB driver only through the normal Windows driver process.",
             "Confirm USB debugging is enabled, then refresh."],
            ["Windows PnP reports a likely phone",
             f"ADB summary: {adb_state}"],
        )
    elif adb_state == "permission_denied":
        add(
            "usb_access_denied", "high", "Windows USB access is denied",
            "ADB reports that the operating system denied access to the USB interface.",
            ["Check Device Manager for a driver or device-status warning.",
             "Use the manufacturer's supported signed USB/ADB driver.",
             "Reconnect through a direct computer USB port and refresh."],
            ["ADB reports no permissions"],
        )
    elif adb_state == "ready":
        add(
            "adb_ready", "info", "ADB transport is ready",
            "At least one Android device is authorised and reachable through ADB.",
            ["Select the device and run the required read-only diagnostics."],
            ["ADB reports an authorised device"],
        )
    elif "mtp_interface" in modes and adb_state == "no_devices":
        add(
            "mtp_without_adb", "medium", "MTP is visible without an ADB interface",
            "Windows identifies an MTP interface, but ADB does not list the handset. File transfer visibility does not establish ADB availability.",
            ["Enable USB debugging in Developer options if ADB diagnostics are required.",
             "Check Device Manager for the separate Android ADB interface.",
             "Use a data-capable cable and refresh."],
            ["Windows USB classification includes MTP",
             "ADB reports no devices"],
        )
    elif adb_state == "no_devices" and physical_state == "no_matching_devices":
        add(
            "no_usb_evidence", "medium", "No phone USB evidence detected",
            "Neither the Windows phone-device scan nor ADB found a likely Android USB device.",
            ["Try a known data-capable cable and another direct USB port.",
             "Unlock the handset and select a data-transfer USB mode.",
             "Check whether Windows Device Manager refreshes when the cable is connected."],
            ["Windows PnP found no matching phone device",
             "ADB reports no devices"],
        )

    if fastboot_tool.get("status") != "available":
        add(
            "fastboot_tool_unavailable", "low", "Fastboot tool unavailable",
            "Fastboot mode checks cannot run because the local Fastboot executable is unavailable. This does not prevent normal ADB use.",
            ["Configure the Fastboot executable path or add Platform-Tools to PATH."],
            ["Fastboot tool status: unavailable"],
        )
    elif fastboot_state == "ready" and adb_state not in {"ready", "unauthorized"}:
        add(
            "fastboot_only", "medium", "Device is visible in Fastboot mode",
            "Fastboot sees a device while normal ADB is not ready. Fastboot and Android ADB are different operating modes.",
            ["If this mode is expected, use only the separately authorised Fastboot diagnostics.",
             "If normal Android access is expected, leave bootloader mode using the handset's documented on-device controls."],
            ["Fastboot reports a device",
             f"ADB summary: {adb_state}"],
        )

    if not findings:
        add(
            "insufficient_evidence", "info", "No specific transport fault isolated",
            "The available scans do not identify a single likely failure point. Review individual USB and toolchain results.",
            ["Refresh USB diagnostics and review the ADB, Fastboot, Windows PnP and toolchain sections."],
            ["No decisive transport-failure pattern matched"],
        )

    high = sum(item["severity"] == "high" for item in findings)
    overall = "attention_required" if high else (
        "operational" if any(item["code"] == "adb_ready" for item in findings)
        else "review"
    )
    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "status": overall,
        "findings": findings,
        "scan_summary": {
            "adb": adb_state,
            "fastboot": fastboot_state,
            "windows_pnp": physical_state,
            "adb_tool": str(adb_tool.get("status") or "unknown"),
            "fastboot_tool": str(fastboot_tool.get("status") or "unknown"),
        },
        "limits": [
            "Findings are rule-based hypotheses, not proof of a failed cable or driver.",
            "Windows PnP device status is not a complete Device Manager problem-code report.",
            "No driver installation, update, removal, pairing, reboot, or device modification is performed.",
        ],
        "read_only": True,
    }


__all__ = ["analyze_transport"]
