"""Phase 8 diagnostic session, finding and report persistence models."""

import json
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


class RepairRecord(Base):
    """Minimal additive repair/work-order record associated with diagnostics."""

    __tablename__ = "repair_records"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    reference: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    device_identifier: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="open", index=True)
    notes: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )

    def to_dict(self):
        return {
            "id": self.id,
            "reference": self.reference,
            "device_identifier": self.device_identifier,
            "status": self.status,
            "notes": self.notes,
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }


class DiagnosticSession(Base):
    __tablename__ = "diagnostic_sessions"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    device_serial_masked: Mapped[str] = mapped_column(String(255), default="")
    connection_mode: Mapped[str] = mapped_column(String(40), default="unknown")
    repair_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("repair_records.id"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(40), default="completed", index=True)
    cancellation_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    modules_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "device_serial_masked": self.device_serial_masked,
            "connection_mode": self.connection_mode,
            "repair_record_id": self.repair_record_id,
            "status": self.status,
            "cancellation_reason": self.cancellation_reason,
            "modules": _loads(self.modules_json) or [],
        }


class DiagnosticResult(Base):
    __tablename__ = "diagnostic_results"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    module: Mapped[str] = mapped_column(String(80), index=True)
    test_key: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(255))
    status: Mapped[str] = mapped_column(String(40), index=True)
    severity: Mapped[str] = mapped_column(String(40), default="info")
    evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "module": self.module,
            "test_key": self.test_key,
            "title": self.title,
            "status": self.status,
            "severity": self.severity,
            "observed_evidence": _loads(self.evidence_json) or [],
            "details": _loads(self.details_json) or {},
        }


class DiagnosticFindingRecord(Base):
    __tablename__ = "diagnostic_findings"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    finding_id: Mapped[str] = mapped_column(String(120), index=True)
    title: Mapped[str] = mapped_column(String(255))
    category: Mapped[str] = mapped_column(String(80), index=True)
    severity: Mapped[str] = mapped_column(String(40), index=True)
    payload_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        payload = _loads(self.payload_json) or {}
        return {
            "id": self.id,
            "session_id": self.session_id,
            "finding_id": self.finding_id,
            "title": self.title,
            "category": self.category,
            "severity": self.severity,
            **payload,
        }


class TechnicianObservation(Base):
    __tablename__ = "technician_observations"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    author: Mapped[str] = mapped_column(String(80), default="local-technician")
    kind: Mapped[str] = mapped_column(String(40), default="observation", index=True)
    text_redacted: Mapped[str] = mapped_column(Text)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "author": self.author,
            "kind": self.kind,
            "text": self.text_redacted,
            "metadata": _loads(self.metadata_json) or {},
        }


class ReportArtifact(Base):
    __tablename__ = "report_artifacts"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    repair_record_id: Mapped[int | None] = mapped_column(
        ForeignKey("repair_records.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True
    )
    format: Mapped[str] = mapped_column(String(10), index=True)
    path: Mapped[str] = mapped_column(Text)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "session_id": self.session_id,
            "repair_record_id": self.repair_record_id,
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "format": self.format,
            "path": self.path,
            "checksum_sha256": self.checksum_sha256,
            "metadata": _loads(self.metadata_json) or {},
        }


class DiagnosticSetting(Base):
    __tablename__ = "diagnostic_settings"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    value_json: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=lambda: datetime.now(UTC)
    )

    def to_dict(self):
        return {"key": self.key, "value": _loads(self.value_json),
                "updated_at": self.updated_at.isoformat() if self.updated_at else None}


Index("ix_diag_session_device", DiagnosticSession.device_serial_masked, DiagnosticSession.created_at)
Index("ix_diag_finding_session", DiagnosticFindingRecord.session_id, DiagnosticFindingRecord.finding_id)

__all__ = [
    "DiagnosticFindingRecord",
    "DiagnosticResult",
    "DiagnosticSession",
    "DiagnosticSetting",
    "RepairRecord",
    "ReportArtifact",
    "TechnicianObservation",
]
