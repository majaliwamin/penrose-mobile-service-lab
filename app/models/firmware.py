from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from enum import Enum

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


class FirmwareFormat(str, Enum):
    ZIP = "ZIP"
    TAR = "TAR"
    TAR_MD5 = "TAR.MD5"
    TGZ = "TGZ"
    GZ = "GZ"
    IMG = "IMG"
    SPARSE_IMG = "SPARSE_IMG"
    PAYLOAD_BIN = "PAYLOAD.BIN"
    OTA = "OTA"
    SAMSUNG = "SAMSUNG"
    PARTITION_IMAGE = "PARTITION_IMAGE"
    UNSUPPORTED = "UNSUPPORTED"


class SourceClassification(str, Enum):
    OFFICIAL = "official"
    OEM = "oem"
    CARRIER = "carrier"
    COMMUNITY = "community"
    UNKNOWN = "unknown"
    UNTRUSTED = "untrusted"


class SignatureStatus(str, Enum):
    VERIFIED = "verified"
    FAILED = "failed"
    UNAVAILABLE = "unavailable"
    NOT_CHECKED = "not_checked"


class ArchiveStatus(str, Enum):
    VALID = "valid"
    INVALID = "invalid"
    INCOMPLETE = "incomplete"
    UNSUPPORTED = "unsupported"
    NOT_CHECKED = "not_checked"


class CompatibilityStatus(str, Enum):
    COMPATIBLE = "COMPATIBLE"
    POSSIBLY_COMPATIBLE = "POSSIBLY COMPATIBLE"
    INCOMPATIBLE = "INCOMPATIBLE"
    INSUFFICIENT_INFORMATION = "INSUFFICIENT INFORMATION"


@dataclass
class CompatibilityAssessment:
    status: CompatibilityStatus
    reasons: list[str] = field(default_factory=list)
    critical_missing: list[str] = field(default_factory=list)
    evidence: dict[str, str | None] = field(default_factory=dict)

    def to_dict(self):
        data = asdict(self)
        data["status"] = self.status.value
        return data

    def to_json(self):
        import json

        return json.dumps(self.to_dict(), ensure_ascii=False)


class FirmwarePackage(Base):
    __tablename__ = "firmware_packages"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    manufacturer: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    exact_model: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    codename: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    hardware_revision: Mapped[str | None] = mapped_column(String(80), nullable=True)
    chipset_manufacturer: Mapped[str | None] = mapped_column(String(80), nullable=True)
    chipset_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    android_version: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    build_number: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    build_fingerprint: Mapped[str | None] = mapped_column(Text, nullable=True)
    security_patch_level: Mapped[str | None] = mapped_column(String(40), nullable=True)
    region: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    release_date: Mapped[str | None] = mapped_column(String(20), nullable=True)

    package_format: Mapped[str] = mapped_column(String(40), default=FirmwareFormat.UNSUPPORTED.value, index=True)
    filename: Mapped[str] = mapped_column(String(500))
    file_path: Mapped[str] = mapped_column(Text)
    file_size: Mapped[int] = mapped_column(Integer, default=0)
    sha256: Mapped[str | None] = mapped_column(String(64), nullable=True, index=True)

    imported_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    source_url: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_classification: Mapped[str] = mapped_column(
        String(40), default=SourceClassification.UNKNOWN.value, index=True
    )
    signature_status: Mapped[str] = mapped_column(
        String(40), default=SignatureStatus.NOT_CHECKED.value, index=True
    )
    archive_status: Mapped[str] = mapped_column(
        String(40), default=ArchiveStatus.NOT_CHECKED.value, index=True
    )
    compatibility_assessment: Mapped[str | None] = mapped_column(String(40), nullable=True, index=True)
    compatibility_explanation: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)

    # Structured inspection results for the UI inspector.
    contents_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    partitions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    integrity_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "manufacturer": self.manufacturer,
            "exact_model": self.exact_model,
            "codename": self.codename,
            "hardware_revision": self.hardware_revision,
            "chipset_manufacturer": self.chipset_manufacturer,
            "chipset_model": self.chipset_model,
            "android_version": self.android_version,
            "build_number": self.build_number,
            "build_fingerprint": self.build_fingerprint,
            "security_patch_level": self.security_patch_level,
            "region": self.region,
            "release_date": self.release_date,
            "package_format": self.package_format,
            "filename": self.filename,
            "file_path": self.file_path,
            "file_size": self.file_size,
            "sha256": self.sha256,
            "imported_at": self.imported_at.isoformat() if self.imported_at else None,
            "source_url": self.source_url,
            "source_classification": self.source_classification,
            "signature_status": self.signature_status,
            "archive_status": self.archive_status,
            "compatibility_assessment": self.compatibility_assessment,
            "compatibility_explanation": self.compatibility_explanation,
            "notes": self.notes,
            "metadata_json": self.metadata_json,
            "integrity_json": self.integrity_json,
            "contents_json": self.contents_json,
            "partitions_json": self.partitions_json,
        }


Index("ix_firmware_hash_model", FirmwarePackage.sha256, FirmwarePackage.exact_model)
Index("ix_firmware_manufacturer_model", FirmwarePackage.manufacturer, FirmwarePackage.exact_model)


__all__ = [
    "ArchiveStatus",
    "CompatibilityAssessment",
    "CompatibilityStatus",
    "FirmwareFormat",
    "FirmwarePackage",
    "SignatureStatus",
    "SourceClassification",
]
