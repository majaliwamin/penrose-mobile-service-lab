"""Consolidated, evidence-led technician report for device connectivity.

The builder consumes already-collected, display-safe observations only. It does
not run commands, infer a confirmed hardware fault, or expose raw identifiers.
"""

from __future__ import annotations

from collections import Counter

from .manufacturer_guidance import manufacturer_guidance


def _text(value, limit=240):
    return str(value or "").strip()[:limit]


def _finding(code, title, severity, confidence, evidence, causes, actions, limitations=None):
    severity = {"success": "info", "action": "warning"}.get(severity, severity)
    if severity not in {"info", "warning", "error", "critical"}:
        severity = "info"
    return {
        "code": code,
        "title": title,
        "severity": severity,
        "confidence": confidence,
        "evidence": evidence,
        "possible_causes": causes,
        "recommended_actions": actions,
        "limitations": limitations or [],
        "confirmed_hardware_fault": False,
    }


def _count(value):
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def build_technician_report(
    *,
    generated_at,
    devices=None,
    usb_diagnosis=None,
    transport_reconciliation=None,
    session_timeline=None,
    errors=None,
):
    """Return a stable JSON-safe report with evidence, confidence and safe steps."""
    devices = devices if isinstance(devices, list) else []
    usb_diagnosis = usb_diagnosis if isinstance(usb_diagnosis, dict) else {}
    diagnosis = usb_diagnosis.get("diagnosis")
    diagnosis = diagnosis if isinstance(diagnosis, dict) else {}
    manufacturer = usb_diagnosis.get("manufacturer_guidance")
    manufacturer = manufacturer if isinstance(manufacturer, dict) else None
    if manufacturer is None:
        identified_device = next(
            (
                item for item in devices
                if isinstance(item, dict)
                and isinstance(item.get("identification"), dict)
            ),
            {},
        )
        identity = identified_device.get("identification", {})
        manufacturer = manufacturer_guidance(
            manufacturer=identity.get("manufacturer"),
            model=identity.get("model"),
            evidence="read-only device identification metadata",
        )
    timeline = session_timeline if isinstance(session_timeline, dict) else {}
    reconciliation = (
        transport_reconciliation
        if isinstance(transport_reconciliation, dict) else {}
    )

    findings = []
    actions_seen = set()
    recommendations = []

    def add_actions(items, source):
        for item in items if isinstance(items, list) else []:
            action = _text(item)
            if action and action.casefold() not in actions_seen:
                actions_seen.add(action.casefold())
                recommendations.append({
                    "step": action,
                    "source": source,
                    "safety": "manual_non_destructive",
                })

    if diagnosis:
        code = _text(diagnosis.get("code"), 80) or "connection_evidence"
        evidence = diagnosis.get("evidence")
        evidence = evidence if isinstance(evidence, dict) else {}
        confidence = "high" if code in {
            "windows_pnp_device_error", "adb_authorization_required",
            "adb_transport_offline", "adb_ready", "fastboot_mode_only",
        } else "medium" if code != "insufficient_connection_evidence" else "low"
        findings.append(_finding(
            code,
            _text(diagnosis.get("title"), 160) or "Connection assessment",
            _text(diagnosis.get("severity"), 24) or "info",
            confidence,
            {"source": "read_only_usb_adb_assessment", **evidence},
            [_text(diagnosis.get("cause"), 300)] if diagnosis.get("cause") else [],
            [_text(item) for item in diagnosis.get("actions", []) if _text(item)],
            ["A diagnosis classifies observed host-side evidence; it does not prove a device hardware fault."],
        ))
        add_actions(diagnosis.get("actions"), "usb_adb_failure_analysis")

    for device in devices:
        if not isinstance(device, dict):
            continue
        state = _text(device.get("connection_state"), 40).lower()
        freshness = device.get("freshness")
        freshness = freshness if isinstance(freshness, dict) else {}
        device_ref = _text(device.get("device_id"), 80)
        evidence = {
            "device_id": device_ref,
            "transport": _text(device.get("transport"), 40),
            "connection_state": state,
            "freshness": _text(freshness.get("status"), 20) or "unknown",
            "provenance": _text(device.get("provenance"), 40) or "unknown",
        }
        if state == "unauthorized":
            actions = ["Unlock the phone and approve the USB debugging authorization prompt on the handset."]
            findings.append(_finding(
                "adb_authorization_pending", "ADB authorization is pending",
                "warning", "high", evidence,
                ["The computer is visible to ADB but has not been authorized by the phone."],
                actions,
                ["Do not bypass or automate the handset authorization prompt."],
            ))
            add_actions(actions, "device_connection_state")
        elif state == "offline":
            actions = ["Wake and unlock the phone, reconnect the data cable or network, then refresh the device list."]
            findings.append(_finding(
                "adb_endpoint_offline", "ADB endpoint is listed but offline",
                "warning", "high", evidence,
                ["ADB cannot currently communicate with this listed endpoint."],
                actions,
                ["Offline status does not identify whether the cause is cable, network, host or handset."],
            ))
            add_actions(actions, "device_connection_state")
        if freshness.get("status") == "stale":
            findings.append(_finding(
                "observation_stale", "Device observation is stale",
                "info", "high", evidence,
                ["The latest observation is older than the freshness threshold or the latest scan failed."],
                ["Run a technician-initiated refresh before relying on this connection state."],
                ["Staleness is not proof that the device disconnected."],
            ))

    if manufacturer:
        add_actions(manufacturer.get("checks"), "manufacturer_manual_guidance")

    if not findings:
        findings.append(_finding(
            "insufficient_evidence", "No specific connectivity fault established",
            "info", "low",
            {"device_count": len(devices), "usb_diagnosis_supplied": bool(usb_diagnosis)},
            ["Available observations do not establish a specific connectivity failure."],
            ["Collect a fresh read-only USB/ADB assessment and review the individual transport observations."],
            ["No automatic scanning or additional device commands were run to generate this report."],
        ))
        add_actions(
            ["Collect a fresh read-only USB/ADB assessment and review the individual transport observations."],
            "report_limitation",
        )

    severities = Counter(item["severity"] for item in findings)
    return {
        "schema_version": 1,
        "generated_at": _text(generated_at, 40),
        "report_type": "technician_connectivity_diagnostic",
        "summary": {
            "device_count": len(devices),
            "finding_count": len(findings),
            "recommendation_count": len(recommendations),
            "severity_counts": dict(sorted(severities.items())),
            "overall_assessment": (
                "actionable_observations" if any(
                    item["severity"] in {"warning", "error", "critical"}
                    for item in findings
                ) else "no_confirmed_fault"
            ),
        },
        "devices": [{
            "device_id": _text(item.get("device_id"), 80),
            "display_name": _text(item.get("display_name"), 100),
            "transport": _text(item.get("transport"), 40),
            "connection_state": _text(item.get("connection_state"), 40),
            "endpoint_masked": _text(item.get("endpoint_masked"), 100),
            "freshness": item.get("freshness", {}),
            "identification": item.get("identification", {}),
            "provenance": _text(item.get("provenance"), 40),
            "confidence": _text(item.get("confidence"), 20),
        } for item in devices if isinstance(item, dict)],
        "findings": findings,
        "recommendations": recommendations,
        "manufacturer_guidance": {
            "manufacturer": _text(manufacturer.get("manufacturer"), 80) or None,
            "identified": bool(manufacturer.get("identified")),
            "checks": [_text(item) for item in manufacturer.get("checks", []) if _text(item)],
            "source": _text(manufacturer.get("source"), 100),
            "read_only": True,
        },
        "transport_reconciliation": {
            "group_count": _count(reconciliation.get("group_count", 0)),
            "policy": _text(reconciliation.get("policy"), 120),
        },
        "history": {
            "persistent": bool(timeline.get("persistent")),
            "scope": _text(timeline.get("scope"), 80) or "unavailable",
            "event_count": _count(timeline.get("event_count", 0)),
        },
        "collection_errors": [_text(item, 200) for item in (errors or []) if _text(item)],
        "limitations": [
            "This report summarizes previously collected observations; it does not initiate discovery.",
            "Possible causes and recommendations are advisory, not proof of root cause.",
            "Device identifiers and endpoints are represented only by stable redacted references or masked values.",
            "No pairing, shell command, driver change, network probe, flashing or device mutation is performed.",
        ],
        "safety": {
            "read_only": True,
            "device_modification": "disabled",
            "automatic_actions": "disabled",
            "raw_identifiers_included": False,
        },
    }


__all__ = ["build_technician_report"]
