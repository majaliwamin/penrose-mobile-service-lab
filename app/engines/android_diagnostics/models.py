from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime


@dataclass
class DiagnosticFinding:
    code: str
    title: str
    severity: str
    message: str
    recommendation: str


@dataclass
class AndroidDeviceSnapshot:
    """Read-only facts collected from one Android device."""

    serial: str
    connection_mode: str = "unknown"
    manufacturer: str | None = None
    model: str | None = None
    product_name: str | None = None
    device: str | None = None
    android_release: str | None = None
    sdk_level: str | None = None
    build_fingerprint: str | None = None
    security_patch_level: str | None = None
    hardware_platform: str | None = None
    bootloader_state: str | None = None
    partitions: dict[str, str] | None = None
    chipset_hint: str | None = None
    battery_level: str | None = None
    battery_status: str | None = None
    battery_status_label: str | None = None
    battery_health: str | None = None
    battery_health_label: str | None = None
    charging_source: str | None = None


@dataclass
class DiagnosticReport:
    created_at: str
    device: AndroidDeviceSnapshot
    findings: list[DiagnosticFinding] = field(default_factory=list)
    raw_properties: dict[str, str] = field(default_factory=dict)
    log_excerpt: list[str] = field(default_factory=list)
    collection_notes: list[str] = field(default_factory=list)

    def to_dict(self):
        return asdict(self)

    @classmethod
    def create(cls, device):
        return cls(datetime.now(UTC).isoformat(), device)


# Numeric values reported by `dumpsys battery`. OEMs sometimes omit or alter
# these fields, so the raw value is always retained alongside the label.
BATTERY_STATUS_LABELS = {
    "1": "unknown",
    "2": "charging",
    "3": "discharging",
    "4": "not charging",
    "5": "full",
}

BATTERY_HEALTH_LABELS = {
    "1": "unknown",
    "2": "good",
    "3": "overheat",
    "4": "dead",
    "5": "over voltage",
    "6": "failure",
    "7": "cold",
}
