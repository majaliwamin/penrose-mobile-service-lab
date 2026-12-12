"""Phase 22 dead-phone intake and evidence-gated bench assessment.

This module records observations for devices that cannot boot or enumerate over
USB. It deliberately does not infer component failure from generic voltage,
current, resistance, or temperature thresholds. Values must come from a real
instrument or an explicitly identified technician observation.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any

ASSESSMENT_STATES = {
    "intake_only",
    "usb_path_unavailable",
    "bench_evidence_recorded",
    "awaiting_qualified_measurements",
}
ALLOWED_SOURCES = {"instrument", "technician"}
MEASUREMENT_UNITS = {
    "battery_voltage": "V",
    "usb_input_voltage": "V",
    "usb_input_current": "A",
    "bench_supply_voltage": "V",
    "bench_supply_current": "A",
    "resistance_to_ground": "ohm",
    "diode_drop_voltage": "V",
    "rail_voltage": "V",
    "rail_resistance_to_ground": "ohm",
    "thermal_temperature": "C",
    "boot_current": "A",
    "power_button_voltage": "V",
    "usb_cc_voltage": "V",
}
BOARD_LEVEL_METRICS = {
    "diode_drop_voltage", "rail_voltage", "rail_resistance_to_ground",
    "thermal_temperature", "power_button_voltage", "usb_cc_voltage",
}
OBSERVED_MODES = {
    "no_response",
    "intermittent",
    "boot_loop",
    "usb_not_detected",
    "charging_port_damaged",
    "charging_port_disconnected",
    "battery_disconnected",
    "unknown",
}


@dataclass(frozen=True)
class MeasurementEvidence:
    metric: str
    value: float
    unit: str
    source: str
    evidence_reference: str
    observed_at: str | None = None
    test_point: str | None = None
    instrument_model: str | None = None
    instrument_id: str | None = None
    test_conditions: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _measurement(item: dict[str, Any]) -> MeasurementEvidence:
    metric = str(item.get("metric", "")).strip()
    if metric not in MEASUREMENT_UNITS:
        raise ValueError(f"unsupported measurement metric: {metric or 'missing'}")
    unit = str(item.get("unit", "")).strip()
    if unit != MEASUREMENT_UNITS[metric]:
        raise ValueError(f"{metric} must use unit {MEASUREMENT_UNITS[metric]}")
    try:
        value = float(item.get("value"))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{metric} requires a numeric reading") from exc
    if not math.isfinite(value) or value < 0:
        raise ValueError(f"{metric} must be a finite non-negative reading")
    source = str(item.get("source", "")).strip().lower()
    if source not in ALLOWED_SOURCES:
        raise ValueError("measurement source must be instrument or technician")
    reference = str(item.get("evidence_reference", "")).strip()
    if not reference or len(reference) > 500:
        raise ValueError("a bounded evidence_reference is required")
    return MeasurementEvidence(
        metric=metric,
        value=value,
        unit=unit,
        source=source,
        evidence_reference=reference,
        observed_at=item.get("observed_at"),
    )


def assess_dead_phone(payload: dict[str, Any]) -> dict[str, Any]:
    """Create an evidence-led assessment without claiming an unmeasured fault."""
    if not isinstance(payload, dict):
        raise TypeError("assessment payload must be an object")

    mode = str(payload.get("reported_mode", "unknown")).strip().lower()
    if mode not in OBSERVED_MODES:
        raise ValueError(f"reported_mode must be one of: {', '.join(sorted(OBSERVED_MODES))}")

    manufacturer = str(payload.get("manufacturer", "")).strip()[:100]
    model = str(payload.get("model", "")).strip()[:120]
    board_revision = str(payload.get("physical_board_revision", "")).strip()[:120]

    measurements_raw = payload.get("measurements", [])
    if not isinstance(measurements_raw, list):
        raise TypeError("measurements must be a list")
    if len(measurements_raw) > 30:
        raise ValueError("at most 30 measurement observations may be submitted")
    measurements = [_measurement(item) for item in measurements_raw]

    # USB scan observations are supporting evidence only. Empty scans never prove
    # physical path unavailability; positive scans establish only an observed interface.
    usb_discovery = payload.get("usb_discovery")
    if usb_discovery is not None and not isinstance(usb_discovery, dict):
        raise TypeError("usb_discovery must be an object")
    usb_discovery = usb_discovery or {}
    scan_status = str(usb_discovery.get("scan_status", "")).strip().lower()
    detected_devices = usb_discovery.get("detected_devices", [])
    if not isinstance(detected_devices, list):
        raise TypeError("usb_discovery.detected_devices must be a list")
    if len(detected_devices) > 100:
        raise ValueError("usb_discovery may contain at most 100 detected devices")
    if scan_status == "completed" and detected_devices:
        usb_path_available = True
        usb_path_status = "supported_interface_detected"
    elif scan_status == "completed":
        usb_path_available = None
        usb_path_status = "no_supported_interface_detected_not_proof_of_unavailability"
    else:
        usb_path_available = None
        usb_path_status = "not_independently_verified"

    bench_used = bool(payload.get("bench_supply_used", False))
    bench_gates = {
        "qualified_technician_confirmed": bool(payload.get("qualified_technician_confirmed", False)),
        "manufacturer_procedure_confirmed": bool(payload.get("manufacturer_procedure_confirmed", False)),
        "polarity_verified": bool(payload.get("polarity_verified", False)),
        "current_limit_verified": bool(payload.get("current_limit_verified", False)),
    }
    if bench_used and not all(bench_gates.values()):
        raise ValueError(
            "bench-supply evidence requires qualified technician, manufacturer procedure, "
            "polarity and current-limit confirmations"
        )
    if bench_used and not any(
        item.metric in {"bench_supply_voltage", "bench_supply_current"} for item in measurements
    ):
        raise ValueError("bench-supply use requires at least one recorded bench-supply measurement")

    usb_unavailable = mode in {
        "usb_not_detected", "charging_port_damaged", "charging_port_disconnected"
    }
    if usb_unavailable:
        # A reported symptom is not an independent USB-path test.
        # Keep the case in evidence gathering until discovery or measurements establish the path.
        state = "bench_evidence_recorded" if bench_used else "awaiting_qualified_measurements"
        next_steps = [
            "Record the physical connector and flex condition; do not treat absent USB enumeration as proof that the mainboard is dead.",
            "Identify the exact model and, where independently verified, the physical board revision.",
            "A qualified technician should follow the device-specific service procedure for battery and board-side power assessment.",
            "Record actual instrument readings with units, instrument identity and evidence references before drawing electrical conclusions.",
        ]
        if bench_used:
            next_steps.append(
                "Correlate the recorded bench readings only with authoritative service data for this exact model and verified board revision."
            )
    elif measurements:
        state = "bench_evidence_recorded" if bench_used else "awaiting_qualified_measurements"
        next_steps = [
            "Correlate each recorded measurement with the exact model and verified board revision.",
            "Compare readings only with authoritative model-specific service documentation and instrument specifications.",
            "Perform the next manufacturer-approved non-destructive test; preserve raw observations separately from interpretations.",
        ]
    else:
        state = "awaiting_qualified_measurements"
        next_steps = [
            "Confirm the complaint and inspect the external power path without applying power blindly.",
            "Check for ADB, Fastboot and raw USB boot modes; record both detected and unavailable channels.",
            "If the charging connector is damaged or disconnected, continue with a qualified board-level assessment rather than requiring USB communication.",
            "Obtain model-specific, manufacturer-approved measurements using calibrated equipment before assigning a component-level fault.",
        ]

    return {
        "schema_version": 1,
        "assessment_type": "dead_phone_initial_assessment",
        "state": state,
        "device": {
            "manufacturer": manufacturer or None,
            "model": model or None,
            "physical_board_revision": board_revision or None,
        },
        "reported_mode": mode,
        "usb_path_available": usb_path_available,
        "usb_path_status": usb_path_status,
        "usb_discovery_evidence": {
            "scan_status": scan_status or "not_provided",
            "detected_device_count": len(detected_devices),
            "evidence_origin": "client_submitted_scan_observation",
            "trusted_as_server_verified": False,
        },
        "bench_supply_used": bench_used,
        "bench_safety_confirmations": bench_gates,
        "measurements": [item.to_dict() for item in measurements],\n        "measurement_quality": {\n            "total": len(measurements),\n            "with_named_test_point": sum(bool(item.test_point) for item in measurements),\n            "with_instrument_identity": sum(bool(item.instrument_model or item.instrument_id) for item in measurements),\n            "with_test_conditions": sum(bool(item.test_conditions) for item in measurements),\n            "interpretation": "Quality metadata supports traceability; missing metadata does not invalidate the numeric observation but limits reproducibility.",\n        },
        "diagnostic_conclusion": {
            "status": "not_confirmed",
            "summary": "No component-level failure is confirmed by this intake assessment.",
            "possible_causes": [],
            "confidence": "low",
            "reason": "Component-level conclusions require model-specific reference data and corroborating physical or instrument evidence.",
        },
        "recommended_next_steps": next_steps,
        "limitations": [
            "A positive supported-interface observation confirms only that interface was seen; an empty or failed scan does not prove physical USB-path unavailability.",
            "USB discovery submitted by the browser is recorded as a client observation and is not cryptographically or server-side attested.",
            "A missing USB connection does not prove that the phone or motherboard is electrically dead.",
            "A recorded voltage, current, resistance, diode-drop or temperature value is not interpreted using universal thresholds.",\n            "Board-level readings require a named test point or rail reference; compare only with a verified matching board revision and authoritative reference data.",
            "No PMIC, charging IC, CPU, RAM, storage or board fault is declared without corroborating evidence.",
            "This workflow records evidence only; it does not power, probe, reboot, flash or modify the device.",
        ],
    }
