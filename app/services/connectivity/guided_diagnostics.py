"""Guided, sanitised Android USB and Wi-Fi verification reports.

This module converts independent read-only scan evidence into cautious
technician guidance. A failed scan is never represented as a successful empty
scan, and raw serials, IP addresses, pairing codes and command output are not
included in the report.
"""

from __future__ import annotations

from datetime import UTC, datetime


def build_verification_report(usb: dict, mdns: dict, snapshot: dict) -> dict:
    """Build a safe diagnostic summary from USB, mDNS and cached observations."""
    adb = usb.get("adb") or {}
    fastboot = usb.get("fastboot") or {}
    physical = usb.get("physical_usb") or {}
    mdns_status = str(mdns.get("status") or "unknown")
    adb_status = str(adb.get("status") or "unknown")
    fastboot_status = str(fastboot.get("status") or "unknown")
    physical_status = str(physical.get("status") or "unknown")

    devices = snapshot.get("devices") or []
    mdns_rows = mdns.get("endpoints") or []
    mdns_rows = [row for row in mdns_rows if isinstance(row, dict)]
    adb_count = int(adb.get("count") or 0)
    fastboot_count = int(fastboot.get("count") or 0)
    physical_count = int(physical.get("count") or 0)
    mdns_count = int(mdns.get("count") or len(mdns_rows))

    positive = adb_count + fastboot_count + physical_count + mdns_count > 0
    failed = any(status == "error" for status in (
        adb_status, fastboot_status, physical_status, mdns_status
    ))
    unsupported = (
        physical_status == "unsupported"
        and adb_status == "unknown"
        and fastboot_status == "unknown"
        and mdns_status == "unknown"
    )
    stale_count = sum(1 for row in devices if row.get("confidence") == "low")
    states = {
        str(row.get("connection_state") or "")
        for row in devices if row.get("confidence") != "low"
    }
    mdns_states = {str(row.get("connection_state") or "") for row in mdns_rows}

    if "authorized" in states or adb.get("summary") == "ready":
        overall = "authorized"
    elif "unauthorized" in states or adb.get("summary") == "unauthorized":
        overall = "detected"
    elif "paired" in mdns_states:
        overall = "paired"
    elif mdns_count:
        overall = "advertised"
    elif positive:
        overall = "detected"
    elif stale_count:
        overall = "stale"
    elif unsupported:
        overall = "unsupported"
    elif failed:
        overall = "unknown"
    elif all(status == "ok" for status in (adb_status, fastboot_status, mdns_status)):
        overall = "not_detected"
    else:
        overall = "unknown"

    guidance = []
    if adb.get("summary") == "unauthorized":
        guidance.append("Unlock the phone and accept the Android USB debugging authorisation prompt. If shown, tick “Always allow from this computer”, then repeat the check.")
    if physical_status == "detected" and adb.get("summary") in {"no_devices", "error"}:
        guidance.append("Windows sees a likely Android USB device but ADB does not. Check the OEM ADB interface driver, USB debugging, and the phone's USB mode.")
    if adb.get("summary") in {"no_devices", "unknown"} and physical_status != "detected":
        guidance.append("Try a known data-capable USB cable and a direct computer USB port; unlock the phone and select File Transfer (MTP) if offered. Charge-only cables will not expose ADB.")
    if adb.get("summary") == "error":
        guidance.append("ADB scan failed. Check Toolchain diagnostics and correct the configured adb.exe path; do not interpret this as proof that no phone is connected.")
    if physical_status == "error":
        guidance.append("Windows Plug-and-Play scan failed. Check PowerShell availability and Windows permissions, then rerun the USB check.")
    if mdns_status == "error":
        guidance.append("Wi-Fi discovery scan failed. Check that ADB is installed and that the host firewall permits local discovery; a failed scan does not mean the phone is absent.")
    if mdns_count:
        guidance.append("A Wi-Fi ADB service was advertised. Advertisement alone does not mean the phone is paired or connected; verify the Wireless debugging screen and use the explicit Pair or Connect action only when intended.")
    if mdns_status == "ok" and not mdns_count:
        guidance.append("No Wi-Fi ADB service was advertised. Put the phone and computer on the same non-isolated network, enable Wireless debugging on the phone, and scan again. Guest Wi-Fi and client isolation can block discovery.")
    if stale_count:
        guidance.append("Some displayed endpoints are last-known observations from a failed scan. Treat them as stale until a successful refresh confirms their current state.")
    if not guidance:
        guidance.append("Detection evidence is available. Review the per-transport states and repeat the check after any cable, driver, authorisation or network change.")

    safe_devices = []
    for row in devices[:50]:
        safe_devices.append({
            "transport": row.get("transport"),
            "state": row.get("connection_state"),
            "endpoint_masked": row.get("endpoint_masked"),
            "confidence": row.get("confidence"),
            "discovery_source": row.get("discovery_source"),
        })

    return {
        "generated_at": datetime.now(UTC).isoformat(),
        "overall_status": overall,
        "scan_integrity": "partial_or_failed" if failed else "complete",
        "counts": {
            "adb": adb_count,
            "fastboot": fastboot_count,
            "windows_pnp": physical_count,
            "wifi_advertisements": mdns_count,
            "stale_cached_endpoints": stale_count,
        },
        "scans": {
            "adb": {"status": adb_status, "summary": adb.get("summary", "unknown")},
            "fastboot": {"status": fastboot_status, "summary": fastboot.get("summary", "unknown")},
            "windows_pnp": {"status": physical_status},
            "wifi_mdns": {"status": mdns_status},
        },
        "observations": safe_devices,
        "guidance": guidance,
        "interpretation": {
            "detected": "A transport can see a device, but ADB authorisation or a usable connection is not yet confirmed.",
            "advertised": "A Wi-Fi ADB service was announced; this is not proof of pairing or connection.",
            "paired": "A pairing record was observed; pairing does not prove a current live connection.",
            "authorized": "ADB reports an authorised device.",
            "stale": "Only last-known device observations remain after a failed scan.",
            "unknown": "At least one required scan failed and no positive device evidence was available.",
            "not_detected": "All relevant scans completed successfully and reported no device. This does not rule out a cable, driver or phone configuration issue.",
            "unsupported": "The current platform does not support one or more requested checks.",
        }.get(overall, "Review the individual transport scan results."),
        "safety": {
            "device_changes": "none",
            "auto_pair_or_connect": False,
            "raw_serials_or_network_addresses": "excluded",
            "pairing_codes_or_credentials": "excluded",
        },
    }
