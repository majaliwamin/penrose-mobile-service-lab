"""Local maintenance job configuration and execution history.

These records never contain secrets, device data or live business records.
Retention applies only to files in explicitly scoped artifact/log directories
under the configured local data directory.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _now():
    return datetime.now(UTC)


def _iso(value):
    return value.isoformat() if value else None


class MaintenanceJob(Base):
    __tablename__ = "maintenance_jobs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, unique=True, index=True)
    job_type: Mapped[str] = mapped_column(String(60), default="retention", nullable=False)
    scope: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    retention_days: Mapped[int] = mapped_column(Integer, nullable=False, default=30)
    interval_hours: Mapped[int] = mapped_column(Integer, nullable=False, default=24)
    enabled: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False, index=True)
    dry_run_default: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    created_by: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)
    last_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    next_run_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True, index=True)

    def to_dict(self):
        return {
            "id": self.id, "name": self.name, "job_type": self.job_type, "scope": self.scope,
            "retention_days": self.retention_days, "interval_hours": self.interval_hours,
            "enabled": bool(self.enabled), "dry_run_default": bool(self.dry_run_default),
            "created_by": self.created_by,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
            "last_run_at": _iso(self.last_run_at), "next_run_at": _iso(self.next_run_at),
        }


class MaintenanceRun(Base):
    __tablename__ = "maintenance_runs"
    __table_args__ = (
        Index("ix_maintenance_runs_job_status", "job_id", "status"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    job_id: Mapped[int] = mapped_column(Integer, ForeignKey("maintenance_jobs.id"), nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="system", nullable=False)
    mode: Mapped[str] = mapped_column(String(20), default="dry_run", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(20), default="success", nullable=False, index=True)
    scanned: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    deleted: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    skipped: Mapped[int] = mapped_column(Integer, default=0, nullable=False)
    preview_json: Mapped[str] = mapped_column(Text, default="[]", nullable=False)
    details_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    error_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": self.id, "job_id": self.job_id, "actor": self.actor, "role": self.role,
            "mode": self.mode, "status": self.status, "scanned": self.scanned,
            "deleted": self.deleted, "skipped": self.skipped,
            "preview": _loads(self.preview_json) or [],
            "details": _loads(self.details_json) or {},
            "error": self.error_redacted,
            "started_at": _iso(self.started_at), "finished_at": _iso(self.finished_at),
        }
