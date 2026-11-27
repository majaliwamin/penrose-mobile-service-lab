"""Read-only connectivity checks. No communications or location history are read."""

import re

from .models import TestResult, detected, inferred, unavailable
from .redaction import snippet


def _setting(gateway, serial, namespace, key):
    result = gateway.adb.shell(serial, ["settings", "get", namespace, key])
    if not result.ok:
        return unavailable(key, "adb_settings_get", result.stderr.strip() or "Unavailable.", status="error")
    value = result.stdout.strip()
    if value in {"", "null"}:
        return unavailable(key, "adb_settings_get", "Setting is not exposed.")
    return detected(key, value, "adb_settings_get", "high", raw=value)


def collect_connectivity(gateway, serial):
    """Collect interface state without reading messages, credentials or location."""
    evidence = []
    wifi = gateway.adb.shell(serial, ["cmd", "wifi", "status"])
    if wifi.ok:
        status = wifi.stdout.strip().splitlines()[0] if wifi.stdout.strip() else None
        evidence.append(detected("wifi_status", status, "cmd_wifi_status", "high", raw=status)
                        if status else unavailable("wifi_status", "cmd_wifi_status", "No status was returned."))
    else:
        evidence.append(unavailable("wifi_status", "cmd_wifi_status", wifi.stderr.strip() or "Unavailable.", status="error"))
    evidence.append(_setting(gateway, serial, "global", "airplane_mode_on"))
    evidence.append(_setting(gateway, serial, "global", "bluetooth_on"))

    telephony = gateway.adb.shell(serial, ["dumpsys", "telephony.registry"])
    if telephony.ok:
        text = telephony.stdout
        sim_state = None
        match = re.search(r"mSimState(?:=|:)\s*([A-Z_]+)", text)
        if match:
            sim_state = match.group(1)
        evidence.append(detected("sim_state", sim_state, "dumpsys_telephony", "medium", raw=sim_state)
                        if sim_state else unavailable("sim_state", "dumpsys_telephony", "SIM state is not exposed."))
        signal = None
        match = re.search(r"signalStrength(?:=|:)\s*([^\n\r]+)", text)
        if match:
            signal = snippet(match.group(1), 80)
        evidence.append(inferred(
            "signal_strength_summary", signal, "dumpsys_telephony",
            "Raw signal values vary by modem and are summarised, not converted to dBm.",
            "low", raw=signal,
        ) if signal else unavailable("signal_strength_summary", "dumpsys_telephony", "Signal strength is not exposed."))
    else:
        evidence.append(unavailable("sim_state", "dumpsys_telephony", telephony.stderr.strip() or "Unavailable.", status="error"))
        evidence.append(unavailable("signal_strength_summary", "dumpsys_telephony", "Unavailable.", status="error"))

    usb = gateway.adb.shell(serial, ["dumpsys", "usb"])
    if usb.ok:
        connected = "connected" in usb.stdout.lower()
        evidence.append(detected("usb_connection_state", connected, "dumpsys_usb", "medium",
                                 raw="connected indicator present" if connected else "no connected indicator"))
    else:
        evidence.append(unavailable("usb_connection_state", "dumpsys_usb", usb.stderr.strip() or "Unavailable.", status="error"))

    features = gateway.adb.shell(serial, ["pm", "list", "features"])
    if features.ok:
        gps_feature = "android.hardware.location.gps" in features.stdout
        evidence.append(detected("gps_hardware_feature", gps_feature, "pm_list_features", "high",
                                 raw="android.hardware.location.gps" if gps_feature else "feature absent"))
        evidence.append(inferred(
            "gps_location_history", "not collected", "pm_list_features",
            "Location history is not collected; only hardware feature availability was checked.",
            "high",
        ))
    else:
        evidence.append(unavailable("gps_hardware_feature", "pm_list_features", features.stderr.strip() or "Unavailable.", status="error"))

    return [TestResult(
        key="connectivity.state",
        module="connectivity",
        title="Connectivity interface state",
        status="passed" if any(item.status == "detected" for item in evidence) else "unsupported",
        severity="info",
        observed_evidence=evidence,
        limitations=[
            "No private communications, credentials, saved networks or personal location history were read.",
            "SIM/signal availability varies substantially by manufacturer and modem.",
        ],
        recommended_inspection_steps=[
            "Confirm symptoms with the customer's own network and accessories before hardware conclusions.",
        ],
        required_tools=[],
        physical_inspection_required="no",
    )]


__all__ = ["collect_connectivity"]
