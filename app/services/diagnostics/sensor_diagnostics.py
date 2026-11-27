"""Sensor availability detection and manual confirmation states."""

import re

from .models import TestResult, detected, manual, unavailable

SENSOR_PATTERNS = {
    "accelerometer": "accelerometer",
    "gyroscope": "gyroscope",
    "magnetometer": "magnetometer|magnetic field",
    "proximity": "proximity",
    "ambient_light": "light sensor|ambient light",
    "barometer": "barometer|pressure sensor",
    "fingerprint": "fingerprint",
}

MANUAL_SENSORS = {"proximity", "ambient_light", "fingerprint"}


def collect_sensors(gateway, serial, observations=None):
    """Detect declared sensors and offer manual confirmation where needed."""
    observations = observations or {}
    result = gateway.adb.shell(serial, ["dumpsys", "sensorservice"])
    text = result.stdout.lower() if result.ok else ""
    evidence = []
    for name, pattern in SENSOR_PATTERNS.items():
        present = bool(re.search(pattern, text))
        if result.ok:
            evidence.append(detected(f"{name}_declared", present, "dumpsys_sensorservice", "medium",
                                     raw=name if present else "not declared"))
        else:
            evidence.append(unavailable(f"{name}_declared", "dumpsys_sensorservice",
                                        result.stderr.strip() or "Unavailable.", status="error"))
        if name in MANUAL_SENSORS:
            answer = observations.get(f"sensor.{name}")
            evidence.append(manual(f"sensor.{name}_confirmation",
                                   answer or "awaiting technician confirmation",
                                   confidence="high" if answer else "low"))

    return [TestResult(
        key="sensors.state",
        module="sensors",
        title="Sensor availability and manual confirmations",
        status="manual" if any(item.status == "manual" for item in evidence) else (
            "passed" if any(item.status == "detected" for item in evidence) else "unsupported"
        ),
        severity="info",
        observed_evidence=evidence,
        instructions=[
            "Use device settings or an approved sensor test utility for manual confirmation.",
            "Record only pass/fail observations; do not retain personal biometric data.",
        ],
        limitations=["Declared sensors are not proof of correct operation."],
        recommended_inspection_steps=["Confirm proximity, ambient light and fingerprint behaviour manually."],
        required_tools=["Approved sensor test utility"],
        physical_inspection_required="unknown",
    )]


__all__ = ["MANUAL_SENSORS", "SENSOR_PATTERNS", "collect_sensors"]
