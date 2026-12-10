import re

from .commands import CommandRunner
from .models import (
    BATTERY_HEALTH_LABELS,
    BATTERY_STATUS_LABELS,
    AndroidDeviceSnapshot,
    DiagnosticFinding,
    DiagnosticReport,
)

PROPERTY_KEYS = {
    "ro.product.manufacturer", "ro.product.model", "ro.product.name",
    "ro.product.device", "ro.build.product", "ro.build.version.release",
    "ro.build.version.sdk", "ro.build.fingerprint",
    "ro.build.version.security_patch", "ro.hardware", "ro.board.platform",
    "ro.soc.model", "ro.boot.hardware", "ro.boot.bootloader", "ro.bootloader",
    "ro.boot.slot_suffix", "ro.boot.dynamic_partitions",
}

# `adb shell getprop` prints "[key]: [value]". Earlier fixtures and some
# helper scripts use "key: [value]"; both are accepted, as is an unbracketed
# value. Greedy value matching preserves colons and brackets inside values.
PROPERTY_PATTERN = re.compile(
    r"^\s*(?:\[(?P<bracketed_key>[^\]]+)\]|(?P<plain_key>[^:\[\]]+))"
    r"\s*:\s*(?:\[(?P<bracketed_value>.*)\]|(?P<plain_value>.*?))\s*$"
)

# ADB serials are opaque tokens (often hexadecimal, "emulator-5554",
# "host:port", or a wireless mDNS instance such as
# "adb-RZ8W408X4SH-BJu9eu._adb-tls-connect._tcp"). Reject whitespace and shell
# metacharacters even though argument arrays already prevent shell
# interpretation.
SERIAL_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]*$")

VALID_ADB_STATES = {
    "device", "unauthorized", "offline", "recovery", "sideload",
    "fastboot", "no permissions",
}

# SoC codes are often embedded in tokens such as "custom_mt6789_board", so a
# plain \b boundary is too strict. A preceding non-alphanumeric character and
# no trailing letter is enough to avoid matching arbitrary prose like "custom".
CHIPSET_PATTERNS = (
    (
        "MediaTek (software-property hint; verify exact model)",
        (
            r"\bmediatek\b", r"\bmtk\b", r"\bdimensity\b",
            r"(?<![A-Za-z0-9])mt\d{3,5}(?![A-Za-z])",
        ),
    ),
    (
        "Qualcomm (software-property hint; verify exact model)",
        (
            r"\bqualcomm\b", r"\bqcom\b", r"\bsnapdragon\b",
            r"(?<![A-Za-z0-9])(?:sm|sdm|msm|qcm|qsm|qc)\d{3,5}(?![A-Za-z])",
        ),
    ),
    (
        "Samsung Exynos (software-property hint; verify exact model)",
        (
            r"(?<![A-Za-z0-9])exynos",
            r"(?<![A-Za-z0-9])s5e\d{3,4}(?![A-Za-z])",
        ),
    ),
    (
        "Google Tensor (software-property hint; verify exact model)",
        (
            r"\btensor\b",
            r"(?<![A-Za-z0-9])gs101(?![A-Za-z])",
        ),
    ),
)

MAX_LOG_LINES = 300
DEFAULT_LOG_LINES = 150


def parse_properties(output):
    """Parse getprop output into a key/value mapping."""
    result = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line:
            continue
        match = PROPERTY_PATTERN.match(line)
        if not match:
            continue
        key = (match.group("bracketed_key") or match.group("plain_key") or "").strip()
        if not key:
            continue
        value = match.group("bracketed_value")
        if value is None:
            value = match.group("plain_value") or ""
        result[key] = value.strip()
    return result


def parse_battery(output):
    """Parse `dumpsys battery` output into a key/value mapping."""
    result = {}
    for raw_line in output.splitlines():
        line = raw_line.strip()
        if not line or ":" not in line:
            continue
        key, value = line.split(":", 1)
        key = key.strip().lstrip("[").strip()
        value = value.strip().rstrip("]").strip()
        if key:
            result[key] = value
    return result


def chipset_hint(props):
    """Return a conservative chipset-family hint, or None."""
    text = " ".join(
        str(props.get(key) or "") for key in (
            "ro.hardware", "ro.board.platform", "ro.soc.model"
        )
    ).lower()
    for label, patterns in CHIPSET_PATTERNS:
        if any(re.search(pattern, text) for pattern in patterns):
            return label
    return None


def normalise_log_limit(value):
    """Clamp an optional log-line request to 1..MAX_LOG_LINES."""
    try:
        limit = int(value)
    except (TypeError, ValueError):
        limit = DEFAULT_LOG_LINES
    return max(1, min(limit, MAX_LOG_LINES))


def is_valid_serial(serial):
    return isinstance(serial, str) and bool(SERIAL_PATTERN.fullmatch(serial))


def _label(value, labels):
    if value is None:
        return None
    return labels.get(str(value).strip())


class AndroidDiagnosticEngine:
    """Read-only Android diagnostics. Never writes to the device."""

    def __init__(self, runner=None):
        self.runner = runner or CommandRunner()

    def list_adb_devices(self):
        result = self.runner.run("adb", ["devices", "-l"])
        if result.returncode:
            return [], [result.stderr.strip() or "ADB unavailable"]

        devices = []
        for raw_line in result.stdout.splitlines():
            line = raw_line.strip()
            if not line or line.lower().startswith("list of devices"):
                continue
            # `adb` sometimes prints "daemon started successfully *" on stdout.
            if "daemon started" in line.lower():
                continue
            parts = line.split()
            if len(parts) < 2 or "*" in parts[0]:
                continue
            if parts[1].lower() == "no" and len(parts) > 2 and parts[2].lower() == "permissions":
                state = "no permissions"
            else:
                state = parts[1].lower()
            if state in VALID_ADB_STATES:
                devices.append((parts[0], state))
        return devices, []

    def list_fastboot_devices(self):
        result = self.runner.run("fastboot", ["devices"])
        if result.returncode:
            return [], [result.stderr.strip() or "Fastboot unavailable"]

        devices = []
        for raw_line in result.stdout.splitlines():
            line = raw_line.strip()
            if not line or line.startswith("<") or "waiting for" in line.lower():
                continue
            parts = line.split()
            if parts:
                devices.append(parts[0])
        return devices, []

    def diagnose_all(self):
        reports = []
        devices, adb_errors = self.list_adb_devices()
        for serial, state in devices:
            if state == "device":
                try:
                    reports.append(self.diagnose(serial))
                    continue
                except ValueError as exc:
                    report = DiagnosticReport.create(AndroidDeviceSnapshot(serial, state))
                    report.findings.append(DiagnosticFinding(
                        "INVALID_SERIAL", "Invalid ADB serial", "warning",
                        str(exc), "Reconnect the device or enumerate it again."
                    ))
                    reports.append(report)
                    continue

            report = DiagnosticReport.create(AndroidDeviceSnapshot(serial, state))
            state_finding = self._state_finding(state)
            if state_finding is not None:
                report.findings.append(state_finding)
            reports.append(report)

        fastboot, fb_errors = self.list_fastboot_devices()
        for serial in fastboot:
            if not any(r.device.serial == serial for r in reports):
                report = DiagnosticReport.create(AndroidDeviceSnapshot(serial, "fastboot"))
                report.findings.append(DiagnosticFinding(
                    "FASTBOOT_DETECTED", "Fastboot mode detected", "info",
                    "The device is visible through Fastboot.",
                    "Verify exact model and firmware compatibility before servicing. No writes are performed."
                ))
                reports.append(report)

        if not reports and (adb_errors or fb_errors):
            report = DiagnosticReport.create(AndroidDeviceSnapshot(""))
            report.collection_notes.extend(adb_errors + fb_errors)
            reports.append(report)
        return reports

    @staticmethod
    def _state_finding(state):
        findings = {
            "unauthorized": (
                "ADB_UNAUTHORIZED", "ADB authorisation required", "warning",
                "The phone has not authorised this computer.",
                "On an owned phone, unlock it and approve the USB debugging prompt. Do not bypass authorisation."
            ),
            "offline": (
                "ADB_OFFLINE", "ADB device offline", "warning",
                "ADB sees the device but cannot communicate with it.",
                "Check cable, USB port and driver, then reconnect."
            ),
            "recovery": (
                "ADB_RECOVERY", "Device is in recovery mode", "info",
                "ADB is available in recovery mode.",
                "Use recovery-specific tooling only when servicing an owned device. No writes are performed."
            ),
            "sideload": (
                "ADB_SIDELOAD", "Device is in sideload mode", "info",
                "ADB is available in sideload mode.",
                "Confirm the intended package before any user-approved sideload. No writes are performed here."
            ),
            "no permissions": (
                "ADB_NO_PERMISSIONS", "ADB permission denied", "warning",
                "The current user is not permitted to access this USB device.",
                "Check udev rules (Linux) or driver installation, using owned hardware only."
            ),
        }
        values = findings.get(state)
        if values is None:
            return None
        return DiagnosticFinding(*values)

    def diagnose(self, serial, include_logs=False, log_lines=DEFAULT_LOG_LINES):
        if not is_valid_serial(serial):
            raise ValueError("A valid ADB serial is required.")

        report = DiagnosticReport.create(AndroidDeviceSnapshot(serial, "adb"))
        result = self.runner.run("adb", ["-s", serial, "shell", "getprop"])
        if result.returncode:
            report.findings.append(DiagnosticFinding(
                "PROPERTY_READ_FAILED", "Could not read Android properties", "warning",
                result.stderr.strip() or "ADB getprop failed.",
                "Check device authorisation, connection and USB driver."
            ))
            return report

        props = parse_properties(result.stdout)
        report.raw_properties = {k: v for k, v in props.items() if k in PROPERTY_KEYS}
        d = report.device
        d.manufacturer = props.get("ro.product.manufacturer")
        d.model = props.get("ro.product.model")
        d.product_name = props.get("ro.product.name") or props.get("ro.build.product")
        d.device = props.get("ro.product.device")
        d.android_release = props.get("ro.build.version.release")
        d.sdk_level = props.get("ro.build.version.sdk")
        d.build_fingerprint = props.get("ro.build.fingerprint")
        d.security_patch_level = props.get("ro.build.version.security_patch")
        d.hardware_platform = props.get("ro.boot.hardware") or props.get("ro.hardware")
        d.bootloader_state = props.get("ro.boot.bootloader") or props.get("ro.bootloader")
        d.partitions = {
            key: value for key, value in props.items()
            if key.startswith("ro.boot.") and ("partition" in key or "slot" in key)
        } or None
        d.chipset_hint = chipset_hint(props)

        if d.chipset_hint:
            report.findings.append(DiagnosticFinding(
                "CHIPSET_HINT", "Chipset family hint", "info", d.chipset_hint,
                "Preliminary software hint only; verify using exact model documentation."
            ))

        battery = self.runner.run("adb", ["-s", serial, "shell", "dumpsys", "battery"])
        if battery.returncode == 0:
            values = parse_battery(battery.stdout)
            level = values.get("level")
            if level and level.isdigit() and 0 <= int(level) <= 100:
                d.battery_level = level
            d.battery_status = values.get("status")
            d.battery_status_label = _label(d.battery_status, BATTERY_STATUS_LABELS)
            d.battery_health = values.get("health")
            d.battery_health_label = _label(d.battery_health, BATTERY_HEALTH_LABELS)
            d.charging_source = next((name for key, name in (
                ("AC powered", "AC"), ("USB powered", "USB"), ("Wireless powered", "wireless")
            ) if values.get(key, "").lower() == "true"), "not reported as charging")
        else:
            report.collection_notes.append("Battery information unavailable.")

        if d.battery_level is not None and int(d.battery_level) <= 15:
            report.findings.append(DiagnosticFinding(
                "BATTERY_LOW", "Battery level is low", "warning",
                "Android reports battery at " + d.battery_level + "%.",
                "Charge using a known-good charger before lengthy diagnostics."
            ))

        if include_logs:
            limit = normalise_log_limit(log_lines)
            logs = self.runner.run(
                "adb", ["-s", serial, "logcat", "-d", "-t", str(limit)], timeout=20
            )
            if logs.returncode == 0:
                report.log_excerpt = logs.stdout.splitlines()[-limit:]
                report.collection_notes.append(
                    "Logs collected; review and redact personal data before sharing."
                )
            else:
                report.collection_notes.append("Logcat collection unavailable or denied.")

        report.findings.append(DiagnosticFinding(
            "READ_ONLY_COMPLETE", "Read-only diagnostic completed", "info",
            "Available Android properties and selected battery fields were collected.",
            "Use findings for triage; confirm hardware faults with suitable bench tests."
        ))
        return report
