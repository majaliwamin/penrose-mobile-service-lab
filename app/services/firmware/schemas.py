"""Value objects returned by the firmware services.

These are deliberately separate from SQLAlchemy rows so the UI and tests can
inspect an import before anything is persisted.
"""

import re
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.engines.android_diagnostics.engine import chipset_hint
from app.models.firmware import (
    ArchiveStatus,
    FirmwareFormat,
    SignatureStatus,
    SourceClassification,
)


@dataclass
class FormatIdentification:
    format: FirmwareFormat
    confidence: str
    reasons: list[str] = field(default_factory=list)
    extension: str | None = None
    magic: str | None = None
    partition_role: str | None = None

    def to_dict(self):
        data = asdict(self)
        data["format"] = self.format.value
        return data


@dataclass
class FirmwareMetadata:
    manufacturer: str | None = None
    exact_model: str | None = None
    codename: str | None = None
    hardware_revision: str | None = None
    chipset_manufacturer: str | None = None
    chipset_model: str | None = None
    android_version: str | None = None
    build_number: str | None = None
    build_fingerprint: str | None = None
    security_patch_level: str | None = None
    region: str | None = None
    release_date: str | None = None
    candidates: dict[str, list[str]] = field(default_factory=dict)
    sources: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def merge(self, other: "FirmwareMetadata") -> "FirmwareMetadata":
        for name in (
            "manufacturer", "exact_model", "codename", "hardware_revision",
            "chipset_manufacturer", "chipset_model", "android_version",
            "build_number", "build_fingerprint", "security_patch_level",
            "region", "release_date",
        ):
            if getattr(self, name) is None and getattr(other, name) is not None:
                setattr(self, name, getattr(other, name))
        for key, values in other.candidates.items():
            current = self.candidates.setdefault(key, [])
            for value in values:
                if value not in current:
                    current.append(value)
        for source in other.sources:
            if source not in self.sources:
                self.sources.append(source)
        for note in other.notes:
            if note not in self.notes:
                self.notes.append(note)
        return self

    def to_dict(self):
        return asdict(self)


@dataclass
class IntegrityCheck:
    name: str
    ok: bool
    detail: str


@dataclass
class IntegrityResult:
    sha256: str | None = None
    md5: str | None = None
    file_size: int = 0
    archive_status: ArchiveStatus = ArchiveStatus.NOT_CHECKED
    signature_status: SignatureStatus = SignatureStatus.UNAVAILABLE
    hash_calculated: bool = False
    hash_matched_reference: bool | None = None
    signature_verified: bool | None = None
    contents: list[str] = field(default_factory=list)
    partitions: list[str] = field(default_factory=list)
    checks: list[IntegrityCheck] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @property
    def safe_to_open(self):
        return self.archive_status in (ArchiveStatus.VALID, ArchiveStatus.NOT_CHECKED)

    def add_check(self, name, ok, detail):
        self.checks.append(IntegrityCheck(name=name, ok=bool(ok), detail=str(detail)))
        return self

    def to_dict(self):
        data = asdict(self)
        data["archive_status"] = self.archive_status.value
        data["signature_status"] = self.signature_status.value
        data["safe_to_open"] = self.safe_to_open
        return data


@dataclass
class ImportStepResult:
    step: str
    status: str
    detail: str


@dataclass
class ImportReport:
    source_path: str
    steps: list[ImportStepResult] = field(default_factory=list)
    format: FirmwareFormat | None = None
    metadata: FirmwareMetadata | None = None
    integrity: IntegrityResult | None = None
    repository_id: int | None = None
    duplicate_of: int | None = None
    source_classification: SourceClassification = SourceClassification.UNKNOWN
    summary: str = ""

    def add_step(self, step, status, detail):
        self.steps.append(ImportStepResult(step=step, status=status, detail=detail))
        return self

    def to_dict(self):
        return {
            "source_path": self.source_path,
            "steps": [asdict(step) for step in self.steps],
            "format": self.format.value if self.format else None,
            "metadata": self.metadata.to_dict() if self.metadata else None,
            "integrity": self.integrity.to_dict() if self.integrity else None,
            "repository_id": self.repository_id,
            "duplicate_of": self.duplicate_of,
            "source_classification": self.source_classification.value,
            "summary": self.summary,
        }


@dataclass
class DeviceContext:
    """Normalised device facts supplied to the compatibility engine."""

    manufacturer: str | None = None
    model: str | None = None
    product_name: str | None = None
    codename: str | None = None
    build_fingerprint: str | None = None
    android_version: str | None = None
    security_patch_level: str | None = None
    hardware_revision: str | None = None
    chipset_manufacturer: str | None = None
    chipset_model: str | None = None
    region: str | None = None
    serial: str | None = None

    @classmethod
    def from_report(cls, report):
        """Build a context from a Phase 6 DiagnosticReport."""
        device = report.device
        chipset = device.chipset_hint
        if not chipset and device.hardware_platform:
            chipset = chipset_hint({"ro.hardware": device.hardware_platform})
        return cls(
            manufacturer=device.manufacturer,
            model=device.model,
            product_name=device.product_name,
            codename=device.device,
            build_fingerprint=device.build_fingerprint,
            android_version=device.android_release,
            security_patch_level=device.security_patch_level,
            hardware_revision=device.hardware_platform,
            chipset_manufacturer=chipset.split(" ")[0] if chipset else None,
            chipset_model=chipset,
            region=region_from_fingerprint(device.build_fingerprint),
            serial=device.serial,
        )

    @classmethod
    def from_dict(cls, data):
        """Build a context from API JSON or a Phase 6 report dictionary.

        Accepts either a direct device object or a full ``DiagnosticReport``
        dictionary containing a ``device`` object.
        """
        source = dict(data or {})
        nested = source.get("device")
        if isinstance(nested, dict):
            values = dict(nested)
        else:
            values = source
            if isinstance(nested, str) and not values.get("codename"):
                values["codename"] = nested

        fingerprint = values.get("build_fingerprint")
        platform = values.get("hardware_platform") or values.get("hardware_revision")
        chipset = values.get("chipset_model") or values.get("chipset_hint")
        if not chipset and platform:
            chipset = chipset_hint({"ro.hardware": platform})
        return cls(
            manufacturer=values.get("manufacturer"),
            model=values.get("model"),
            product_name=values.get("product_name"),
            codename=values.get("codename") or values.get("device"),
            build_fingerprint=fingerprint,
            android_version=values.get("android_version") or values.get("android_release"),
            security_patch_level=values.get("security_patch_level"),
            hardware_revision=platform,
            chipset_manufacturer=(
                values.get("chipset_manufacturer")
                or (chipset.split(" ")[0] if chipset else None)
            ),
            chipset_model=chipset,
            region=values.get("region") or region_from_fingerprint(fingerprint),
            serial=values.get("serial"),
        )


def region_from_fingerprint(fingerprint: str | None):
    """Return a region only when explicitly present; firmware region is not
    reliably encoded in a build fingerprint, so this is usually None."""
    if not fingerprint:
        return None
    known = {"GLOBAL", "GL", "EU", "EEA", "CN", "IN", "ID", "SEA", "OXA", "US", "CA", "TR", "BR", "RU"}
    tokens = {token.upper() for token in re.split(r"[^A-Za-z0-9]+", fingerprint) if token}
    match = tokens & known
    return min(match) if match else None


def from_path(path):
    return Path(path)
