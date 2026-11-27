"""Thermal sensor inspection and threshold evaluation."""

import re

from .models import TestResult, detected, inferred, unavailable
from .utils import lines_with


def _parse_thermal_temperatures(text):
    values = []
    for match in re.finditer(r"(?:temp|temperature)[=:\s]+(-?\d+(?:\.\d+)?)\s*(?:C|°C|celsius)?", text or "", re.IGNORECASE):
        try:
            value = float(match.group(1))
        except ValueError:
            continue
        values.append(value / 10.0 if value > 100 else value)
    return values


def collect_thermal(gateway, serial, thresholds, cpu_utilisation=None):
    """Report available thermal sensors; unavailable sensors stay explicit."""
    thermal = gateway.adb.shell(serial, ["dumpsys", "thermalservice"])
    zone = gateway.adb.shell(serial, ["cat", "/sys/class/thermal/thermal_zone0/temp"])
    temperatures = _parse_thermal_temperatures(thermal.stdout)
    zone_value = None
    if zone.ok:
        try:
            raw = int(str(zone.stdout).strip())
            zone_value = raw / 10.0 if raw > 100 else float(raw)
        except ValueError:
            zone_value = None
    if zone_value is not None:
        temperatures.append(zone_value)

    evidence = []
    if temperatures:
        maximum = max(temperatures)
        evidence.append(detected(
            "maximum_reported_temperature_c", maximum, "dumpsys_thermalservice/sysfs", "medium",
            raw=str(temperatures),
        ))
        evidence.append(detected(
            "thermal_sensor_sample_count", len(temperatures), "dumpsys_thermalservice/sysfs", "medium"
        ))
    else:
        evidence.append(unavailable(
            "thermal_sensors", "dumpsys_thermalservice/sysfs",
            "No thermal sensor values were exposed by this device.",
            status="unsupported" if thermal.ok else "error",
        ))

    throttle_lines = lines_with(thermal.stdout, "throttl", "overheat", "shutdown") if thermal.ok else []
    evidence.append(detected(
        "thermal_warning_indicator_count", len(throttle_lines), "dumpsys_thermalservice", "low",
        raw="\n".join(throttle_lines) if throttle_lines else "no indicators",
    ) if thermal.ok else unavailable(
        "thermal_warning_indicators", "dumpsys_thermalservice", thermal.stderr.strip() or "Unavailable.", status="error"
    ))

    warnings = []
    maximum = max(temperatures) if temperatures else None
    if maximum is not None:
        if maximum >= thresholds.cpu_temperature_critical_c:
            warnings.append(
                f"Maximum reported temperature {maximum} C meets or exceeds critical threshold "
                f"{thresholds.cpu_temperature_critical_c} C."
            )
        elif maximum >= thresholds.cpu_temperature_warning_c:
            warnings.append(
                f"Maximum reported temperature {maximum} C meets or exceeds warning threshold "
                f"{thresholds.cpu_temperature_warning_c} C."
            )
    if throttle_lines:
        warnings.append(f"{len(throttle_lines)} thermal throttling/overheat indicator(s) were observed.")

    if maximum is not None and cpu_utilisation is not None and cpu_utilisation >= thresholds.thermal_throttle_cpu_warning_percent:
        evidence.append(inferred(
            "thermal_cpu_correlation",
            "Elevated CPU utilisation and elevated temperature observed together",
            "dumpsys_thermalservice+sysfs:/proc/stat",
            f"CPU utilisation {cpu_utilisation}% met configured "
            f"{thresholds.thermal_throttle_cpu_warning_percent}% and temperature {maximum} C was reported.",
            "low",
        ))
    else:
        evidence.append(unavailable(
            "thermal_cpu_correlation", "dumpsys_thermalservice+sysfs:/proc/stat",
            "Both temperature and CPU utilisation are needed for this correlation.",
        ))

    return [TestResult(
        key="thermal.state",
        module="thermal",
        title="Thermal sensors and throttling indicators",
        status="warning" if warnings else ("passed" if temperatures else "unsupported"),
        severity="warning" if warnings else "info",
        observed_evidence=evidence,
        limitations=[
            "Sensor names are not retained; unavailable sensors are reported as a count only.",
            "Thresholds are triage values, not manufacturer specifications.",
        ],
        recommended_inspection_steps=[
            "Reproduce the fault while logging temperatures with a redacted log capture.",
            "Use a connected, identified thermal camera if external confirmation is required.",
        ],
        required_tools=["Redacted log collection", "Thermal camera (optional)"],
        physical_inspection_required="unknown" if warnings else "no",
    )]


__all__ = ["collect_thermal"]
