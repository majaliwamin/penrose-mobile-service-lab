"""CPU, memory and performance diagnostics using read-only system interfaces."""

import re

from .models import TestResult, detected, inferred, unavailable
from .utils import first_int


def _cpu_utilisation(stat_output):
    line = next((item for item in (stat_output or "").splitlines() if item.startswith("cpu ")), None)
    if not line:
        return None
    values = [int(value) for value in line.split()[1:] if str(value).isdigit()]
    if len(values) < 5:
        return None
    idle = values[3] + values[4]
    total = sum(values)
    if total <= 0:
        return None
    return round(100.0 * (total - idle) / total, 1)


def _memory_percent(meminfo):
    total = first_int(r"^MemTotal:\s*(\d+)\s*kB", meminfo)
    available = first_int(r"^MemAvailable:\s*(\d+)\s*kB", meminfo)
    if not total or available is None:
        return None
    return round(100.0 * (total - available) / total, 1)


def collect_cpu_performance(gateway, serial, thresholds):
    """Collect CPU/memory facts. Missing OEM fields remain unavailable."""
    cpu = gateway.adb.shell(serial, ["cat", "/proc/cpuinfo"])
    stat = gateway.adb.shell(serial, ["cat", "/proc/stat"])
    memory = gateway.adb.shell(serial, ["cat", "/proc/meminfo"])
    cpuinfo_summary = gateway.adb.shell(serial, ["dumpsys", "cpuinfo"])

    evidence = []
    model = None
    match = re.search(r"^model name\s*:\s*(.+)$", cpu.stdout or "", re.MULTILINE)
    if match:
        model = match.group(1).strip()
    evidence.append(detected("cpu_model", model, "sysfs:/proc/cpuinfo", "medium", raw=model)
                    if model else unavailable("cpu_model", "sysfs:/proc/cpuinfo", "Model name is not exposed."))
    cores = len(re.findall(r"^processor\s*:\s*\d+", cpu.stdout or "", re.MULTILINE))
    evidence.append(detected("cpu_cores", cores, "sysfs:/proc/cpuinfo") if cores else unavailable(
        "cpu_cores", "sysfs:/proc/cpuinfo", "Processor entries are not exposed."
    ))

    freq = first_int(r"^cpu MHz\s*:\s*(\d+)", cpu.stdout)
    evidence.append(detected("cpu_frequency_mhz", freq, "sysfs:/proc/cpuinfo", "medium", raw=freq)
                    if freq else unavailable("cpu_frequency_mhz", "sysfs:/proc/cpuinfo", "Current frequency is not exposed."))

    utilisation = _cpu_utilisation(stat.stdout)
    evidence.append(detected("cpu_utilisation_percent_since_boot", utilisation, "sysfs:/proc/stat", "medium")
                    if utilisation is not None else unavailable(
                        "cpu_utilisation_percent_since_boot", "sysfs:/proc/stat", "CPU stat line was not exposed."
                    ))
    mem_percent = _memory_percent(memory.stdout)
    evidence.append(detected("memory_utilisation_percent", mem_percent, "sysfs:/proc/meminfo", "medium")
                    if mem_percent is not None else unavailable(
                        "memory_utilisation_percent", "sysfs:/proc/meminfo", "MemAvailable is not exposed."
                    ))

    process_count = len([
        line for line in (cpuinfo_summary.stdout or "").splitlines()
        if re.search(r"\d+%\s+\d+", line)
    ])
    if cpuinfo_summary.ok:
        evidence.append(detected("background_process_sample_count", process_count, "dumpsys_cpuinfo", "low",
                                 raw=f"{process_count} process rows counted"))
    else:
        evidence.append(unavailable("background_process_sample_count", "dumpsys_cpuinfo", "Unavailable.", status="error"))

    warnings = []
    if utilisation is not None and utilisation >= thresholds.cpu_utilisation_warning_percent:
        warnings.append(
            f"Average CPU utilisation since boot is {utilisation}%, at or above configured "
            f"{thresholds.cpu_utilisation_warning_percent}%."
        )
    if mem_percent is not None and mem_percent >= thresholds.memory_utilisation_warning_percent:
        warnings.append(
            f"Memory utilisation is {mem_percent}%, at or above configured "
            f"{thresholds.memory_utilisation_warning_percent}%."
        )
    evidence.append(inferred(
        "utilisation_interpretation",
        "Cumulative since boot, not a live sample" if utilisation is not None else None,
        "sysfs:/proc/stat",
        "A single /proc/stat snapshot yields cumulative utilisation since boot; it cannot identify a current spike.",
        "medium",
    ) if utilisation is not None else unavailable(
        "utilisation_interpretation", "sysfs:/proc/stat", "No utilisation value was available."
    ))

    return [TestResult(
        key="cpu_performance.state",
        module="cpu_performance",
        title="CPU and memory utilisation",
        status="warning" if warnings else "passed",
        severity="warning" if warnings else "info",
        observed_evidence=evidence,
        limitations=[
            "Manufacturer thermal and frequency interfaces vary; unavailable fields are not treated as failures.",
            "No synthetic load or benchmark was run.",
        ],
        recommended_inspection_steps=[
            "Repeat during the reported fault condition if cumulative values appear abnormal.",
            "Correlate with thermal evidence before suspecting cooling or thermal-management problems.",
        ],
        required_tools=[],
        physical_inspection_required="unknown" if warnings else "no",
    )]


__all__ = ["collect_cpu_performance"]
