"""Read-only storage inspection. No writes, stress tests or bad-block scans."""

from .models import TestResult, detected, inferred, unavailable
from .utils import lines_with


def _df_row(result):
    lines = [line.strip() for line in result.stdout.splitlines() if line.strip()]
    if len(lines) < 2:
        return {}
    header = lines[0].split()
    values = lines[1].split()
    if len(values) < len(header):
        return {}
    return dict(zip(header, values))


def collect_storage(gateway, serial, thresholds, log_lines=None):
    """Collect filesystem, mount and error indicators without touching storage."""
    tests = []
    df_result = gateway.adb.shell(serial, ["df", "-h", "/data"])
    row = _df_row(df_result) if df_result.ok else {}
    evidence = []
    if row:
        for label, key in (("filesystem", "Filesystem"), ("size", "Size"),
                           ("used", "Used"), ("available", "Avail")):
            if key in row:
                evidence.append(detected(f"data_{label}", row[key], "adb_shell_df", "medium", raw=row[key]))
        if "Use%" in row:
            evidence.append(detected("data_used_percent", row["Use%"], "adb_shell_df", "medium"))
    else:
        evidence.append(unavailable(
            "data_filesystem_usage", "adb_shell_df",
            df_result.stderr.strip() or "df output was not available or not parseable.",
            status="error" if not df_result.ok else "unavailable",
        ))
    tests.append(TestResult(
        key="storage.filesystem_usage",
        module="storage",
        title="Data filesystem usage",
        status="passed" if row else "unsupported" if df_result.ok else "error",
        severity="info",
        observed_evidence=evidence,
        limitations=["Usage is a snapshot; no write or read stress test was performed."],
        physical_inspection_required="no",
    ))

    mounts_result = gateway.adb.shell(serial, ["cat", "/proc/mounts"])
    ro_entries = []
    data_entry = None
    if mounts_result.ok:
        for line in mounts_result.stdout.splitlines():
            parts = line.split()
            if len(parts) < 4:
                continue
            if parts[1] == "/data":
                data_entry = parts[3]
            if ",ro," in f",{parts[3]}," or parts[3] == "ro":
                ro_entries.append(parts[1])
    mount_evidence = []
    if data_entry is not None:
        mount_evidence.append(detected(
            "data_mount_options", data_entry, "sysfs:/proc/mounts", "high", raw=data_entry
        ))
        if "ro" in data_entry.split(","):
            mount_evidence.append(inferred(
                "data_read_only", True, "sysfs:/proc/mounts",
                "/data mount options include 'ro'; Android may deliberately mount read-only in some modes.",
                "high", raw=data_entry,
            ))
        else:
            mount_evidence.append(detected("data_read_only", False, "sysfs:/proc/mounts", "high"))
    else:
        mount_evidence.append(unavailable(
            "data_mount_state", "sysfs:/proc/mounts", "/data mount entry was not exposed."
        ))
    if ro_entries:
        mount_evidence.append(inferred(
            "read_only_mounts", ro_entries, "sysfs:/proc/mounts",
            "Mount options contain read-only flags; this is not proof of a hardware fault.",
            "medium", raw=",".join(ro_entries),
        ))
    tests.append(TestResult(
        key="storage.mount_state",
        module="storage",
        title="Mount state and read-only indicators",
        status="passed" if data_entry else "unsupported",
        severity="info",
        observed_evidence=mount_evidence,
        limitations=["Mount options vary by Android version and device state."],
        physical_inspection_required="no",
    ))

    disk_result = gateway.adb.shell(serial, ["dumpsys", "diskstats"])
    error_lines = lines_with(disk_result.stdout, "error", "failure", "bad block", "i/o error") if disk_result.ok else []
    error_count = len(error_lines)
    storage_evidence = [
        detected("storage_error_indicator_count", error_count, "dumpsys_diskstats", "medium",
                 raw="\n".join(error_lines) if error_lines else "no error indicators"),
    ]
    status = "warning" if error_count >= thresholds.storage_error_warning_count else "passed"
    if not disk_result.ok:
        status = "error"
        storage_evidence.append(unavailable(
            "storage_error_indicators", "dumpsys_diskstats",
            disk_result.stderr.strip() or "diskstats unavailable.", status="error"
        ))
    tests.append(TestResult(
        key="storage.error_indicators",
        module="storage",
        title="Storage-related error indicators",
        status=status,
        severity="warning" if status == "warning" else "info",
        observed_evidence=storage_evidence,
        limitations=[
            f"Configured warning threshold: {thresholds.storage_error_warning_count} matching indicators.",
            "Only accessible system output was inspected; no low-level media scan was run.",
        ],
        recommended_inspection_steps=[
            "Correlate with logcat storage/kernel events before concluding media failure.",
            "Back up user data before any further service action." if error_count else "No action required from this check alone.",
        ],
        required_tools=[] if not error_count else ["Redacted log collection", "Device-specific service documentation"],
        physical_inspection_required="unknown" if error_count else "no",
    ))
    return tests


__all__ = ["collect_storage"]
