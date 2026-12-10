"""Persistent instrument registry and measurement records."""
import json
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _loads(value):
    try:
        return json.loads(value) if value else {}
    except (TypeError, ValueError):
        return {}


class DiagnosticInstrument(Base):
    __tablename__ = "diagnostic_instruments"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    instrument_id: Mapped[str] = mapped_column(String(180), unique=True, index=True)
    kind: Mapped[str] = mapped_column(String(60), index=True)
    manufacturer: Mapped[str] = mapped_column(String(120))
    model: Mapped[str] = mapped_column(String(160))
    serial_masked: Mapped[str | None] = mapped_column(String(120), nullable=True)
    status: Mapped[str] = mapped_column(String(30), default="registered", index=True)
    protocol_status: Mapped[str] = mapped_column(String(30), default="unsupported")
    calibration_status: Mapped[str] = mapped_column(String(30), default="unknown")
    calibration_due_at: Mapped[str | None] = mapped_column(String(80), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC))

    def to_dict(self):
        return {
            "id": self.id, "instrument_id": self.instrument_id, "kind": self.kind,
            "manufacturer": self.manufacturer, "model": self.model,
            "serial_masked": self.serial_masked, "status": self.status,
            "protocol_status": self.protocol_status,
            "calibration_status": self.calibration_status,
            "calibration_due_at": self.calibration_due_at,
            "metadata": _loads(self.metadata_json),
            "created_at": self.created_at.isoformat() if self.created_at else None,
            "updated_at": self.updated_at.isoformat() if self.updated_at else None,
        }


class InstrumentMeasurement(Base):
    __tablename__ = "instrument_measurements"
    __table_args__ = (
        Index("ix_instrument_measurements_instrument_created", "instrument_record_id", "created_at"),
        Index("ix_instrument_measurements_repair_created", "repair_record_id", "created_at"),
        Index("ix_instrument_measurements_session_created", "diagnostic_session_id", "created_at"),
    )

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    instrument_record_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_instruments.id"), index=True)
    diagnostic_session_id: Mapped[int | None] = mapped_column(ForeignKey("diagnostic_sessions.id"), nullable=True, index=True)
    repair_record_id: Mapped[int | None] = mapped_column(ForeignKey("repair_records.id"), nullable=True, index=True)
    evidence_id: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    metric: Mapped[str] = mapped_column(String(60), index=True)
    value: Mapped[str] = mapped_column(String(80))
    unit: Mapped[str] = mapped_column(String(20))
    source_type: Mapped[str] = mapped_column(String(30))
    protocol_status: Mapped[str] = mapped_column(String(30))
    observed_at: Mapped[str] = mapped_column(String(80), index=True)
    actor: Mapped[str] = mapped_column(String(120))
    evidence_json: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=lambda: datetime.now(UTC), index=True)

    def to_dict(self):
        return {
            "id": self.id, "instrument_record_id": self.instrument_record_id,
            "diagnostic_session_id": self.diagnostic_session_id,
            "repair_record_id": self.repair_record_id, "evidence_id": self.evidence_id,
            "metric": self.metric, "value": self.value, "unit": self.unit,
            "source_type": self.source_type, "protocol_status": self.protocol_status,
            "observed_at": self.observed_at, "actor": self.actor,
            "evidence": _loads(self.evidence_json),
            "created_at": self.created_at.isoformat() if self.created_at else None,
        }
