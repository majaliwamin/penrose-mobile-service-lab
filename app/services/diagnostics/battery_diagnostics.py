"""Non-destructive battery diagnostics based only on Android-reported values."""

from app.engines.android_diagnostics.engine import parse_battery
from app.engines.android_diagnostics.models import (
    BATTERY_HEALTH_LABELS,
    BATTERY_STATUS_LABELS,
)

from .models import TestResult, detected, unavailable
from .utils import first_int


def _evidence(name, value, source, raw, confidence="medium"):
    if value is None or value == "":
        return unavailable(name, source, "Value is not exposed by this Android build.")
    return detected(name, value, source, confidence, raw=raw)


def collect_battery(gateway, serial, thresholds):
    """Return battery test results. No capacity or health percentage is inferred."""
    values = {}
    source = "dumpsys_battery"
    result = gateway.adb.shell(serial, ["dumpsys", "battery"])
    if result.ok:
        values = parse_battery(result.stdout)
    props_result = gateway.adb.shell(serial, ["dumpsys", "batteryproperties"])
    if props_result.ok:
        for line in props_result.stdout.splitlines():
            if ":" not in line:
                continue
            key, value = line.split(":", 1)
            values.setdefault(key.strip().lstrip("[").strip(), value.strip().rstrip("]").strip())

    evidence = []
    level = first_int(r"^level:\s*(\d+)", "\n".join(f"{k}: {v}" for k, v in values.items()))
    if level is not None and 0 <= level <= 100:
        evidence.append(_evidence("battery_level_percent", level, source, values.get("level")))
    else:
        evidence.append(unavailable("battery_level_percent", source, "No valid charge level was reported."))

    status = values.get("status")
    status_label = BATTERY_STATUS_LABELS.get(str(status)) if status else None
    evidence.append(_evidence(
        "charging_status", status_label or status, source,
        f"status: {status}" if status else None,
    ))
    health = values.get("health")
    health_label = BATTERY_HEALTH_LABELS.get(str(health)) if health else None
    evidence.append(_evidence(
        "reported_battery_health", health_label or health, source,
        f"health: {health}" if health else None,
    ))

    temp_raw = values.get("temperature")
    temp_c = None
    if temp_raw and str(temp_raw).lstrip("-").isdigit():
        temp_c = round(int(temp_raw) / 10.0, 1)
    evidence.append(detected(
        "battery_temperature_c", temp_c, source, "medium",
        raw=f"temperature: {temp_raw} (Android reports tenths of a degree Celsius)",
    ) if temp_c is not None else unavailable(
        "battery_temperature_c", source, "Temperature is not exposed by this device."
    ))

    voltage = first_int(r"^voltage:\s*(\d+)", "\n".join(f"{k}: {v}" for k, v in values.items()))
    evidence.append(_evidence("battery_voltage_mv", voltage, source, values.get("voltage")))
    current = values.get("current now") or values.get("current_now")
    evidence.append(_evidence("battery_current_ua", int(current) if str(current or "").lstrip("-").isdigit() else None,
                              source, current))
    cycles = first_int(r"^cycle[_ ]?count:\s*(\d+)", "\n".join(f"{k}: {v}" for k, v in values.items()))
    evidence.append(_evidence("battery_cycle_count", cycles, "dumpsys_batteryproperties", cycles))
    technology = values.get("technology")
    evidence.append(_evidence("charging_technology", technology, source, technology))

    warnings = []
    limitations = []
    if temp_c is not None:
        if temp_c >= thresholds.battery_temperature_critical_c:
            warnings.append(
                f"Battery temperature {temp_c} C meets or exceeds critical threshold "
                f"{thresholds.battery_temperature_critical_c} C."
            )
        elif temp_c >= thresholds.battery_temperature_warning_c:
            warnings.append(
                f"Battery temperature {temp_c} C meets or exceeds warning threshold "
                f"{thresholds.battery_temperature_warning_c} C."
            )
    else:
        limitations.append("Temperature threshold could not be evaluated.")
    if voltage is not None:
        if voltage < thresholds.battery_voltage_low_mv:
            warnings.append(
                f"Reported voltage {voltage} mV is below configured low threshold "
                f"{thresholds.battery_voltage_low_mv} mV."
            )
        elif voltage > thresholds.battery_voltage_high_mv:
            warnings.append(
                f"Reported voltage {voltage} mV is above configured high threshold "
                f"{thresholds.battery_voltage_high_mv} mV."
            )
    if level is not None and level <= thresholds.battery_level_low_percent:
        warnings.append(
            f"Charge level {level}% is at or below configured low threshold "
            f"{thresholds.battery_level_low_percent}%."
        )

    limitations.extend([
        (
            "Thresholds are configurable triage values, not device specifications; warning "
            f"threshold {thresholds.battery_temperature_warning_c} C and critical threshold "
            f"{thresholds.battery_temperature_critical_c} C were applied to Android-reported temperature."
        ),
        "Android does not expose reliable actual capacity, state-of-health percentage or internal resistance here.",
        "No claim of battery health percentage is made from a calculated value alone.",
    ])
    if not result.ok:
        limitations.append(result.stderr.strip() or "Battery dumpsys command failed.")
    return [TestResult(
        key="battery.reported_state",
        module="battery",
        title="Reported battery state",
        status="warning" if warnings else ("unsupported" if all(item.value is None for item in evidence) else "passed"),
        severity="warning" if warnings else "info",
        observed_evidence=evidence,
        limitations=limitations,
        recommended_inspection_steps=[
            "Use a connected, identified USB power analyser to verify voltage/current under controlled load.",
            "Inspect battery and connector physically if temperature or voltage warnings persist.",
        ],
        required_tools=["USB power analyser", "Insulated probe set", "Device-specific service documentation"],
        physical_inspection_required="unknown" if not warnings else "yes",
    )]


__all__ = ["collect_battery"]
