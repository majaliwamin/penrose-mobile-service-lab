"""Phase 9 controlled repair workflow persistence models.

All tables are additive and link back to Phase 8 ``repair_records`` and
``diagnostic_sessions``. Raw device serials, firmware paths and command output
are never stored here; only masked identifiers, digests and redacted evidence
are persisted.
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


class RepairPlan(Base):
    __tablename__ = "repair_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    diagnostic_session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), default=_now, onupdate=_now
    )
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    status: Mapped[str] = mapped_column(String(40), default="planned", index=True)
    device_serial_masked: Mapped[str] = mapped_column(String(255))
    device_serial_digest: Mapped[str] = mapped_column(String(64), index=True)
    firmware_package_id: Mapped[int | None] = mapped_column(
        ForeignKey("firmware_packages.id"), nullable=True, index=True
    )
    actions_json: Mapped[str] = mapped_column(Text)
    warnings_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "repair_record_id": self.repair_record_id,
            "diagnostic_session_id": self.diagnostic_session_id,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "actor": self.actor,
            "status": self.status,
            "device_serial_masked": self.device_serial_masked,
            "device_serial_digest": self.device_serial_digest,
            "firmware_package_id": self.firmware_package_id,
            "actions": _loads(self.actions_json) or [],
            "warnings": _loads(self.warnings_json) or [],
            "notes": self.notes_redacted,
            "metadata": _loads(self.metadata_json) or {},
        }


class RepairPreflight(Base):
    __tablename__ = "repair_preflights"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    status: Mapped[str] = mapped_column(String(40), default="blocked", index=True)
    checks_json: Mapped[str] = mapped_column(Text)
    identity_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    compatibility_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    blockers_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    warnings_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    firmware_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    digest: Mapped[str] = mapped_column(String(64))

    def to_dict(self):
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "status": self.status,
            "checks": _loads(self.checks_json) or [],
            "identity": _loads(self.identity_json) or {},
            "compatibility": _loads(self.compatibility_json) or {},
            "blockers": _loads(self.blockers_json) or [],
            "warnings": _loads(self.warnings_json) or [],
            "firmware_snapshot": _loads(self.firmware_snapshot_json) or {},
            "digest": self.digest,
        }


class RepairConfirmation(Base):
    __tablename__ = "repair_confirmations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    preflight_id: Mapped[int] = mapped_column(ForeignKey("repair_preflights.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    status: Mapped[str] = mapped_column(String(40), default="active", index=True)
    text_redacted: Mapped[str] = mapped_column(String(255))
    warnings_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    assertions_json: Mapped[str] = mapped_column(Text)
    digest: Mapped[str] = mapped_column(String(64), index=True)
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "preflight_id": self.preflight_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "status": self.status,
            "confirmation_text": self.text_redacted,
            "warnings_acknowledged": self.warnings_acknowledged,
            "assertions": _loads(self.assertions_json) or {},
            "digest": self.digest,
            "notes": self.notes_redacted,
        }


class RepairStepExecution(Base):
    __tablename__ = "repair_step_executions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    confirmation_id: Mapped[int] = mapped_column(ForeignKey("repair_confirmations.id"), index=True)
    operation_id: Mapped[str] = mapped_column(String(80), index=True)
    sequence: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(40), default="pending", index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    command_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    command_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    error_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    rollback_attempted: Mapped[bool] = mapped_column(Boolean, default=False)

    def to_dict(self):
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "confirmation_id": self.confirmation_id,
            "operation_id": self.operation_id,
            "sequence": self.sequence,
            "status": self.status,
            "actor": self.actor,
            "started_at": _iso(self.started_at),
            "finished_at": _iso(self.finished_at),
            "command": _loads(self.command_json) or {},
            "command_digest": self.command_digest,
            "result": _loads(self.result_json) or {},
            "error": self.error_redacted,
            "rollback_attempted": self.rollback_attempted,
        }


class RepairRollback(Base):
    __tablename__ = "repair_rollbacks"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    step_id: Mapped[int] = mapped_column(ForeignKey("repair_step_executions.id"), index=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    operation_id: Mapped[str] = mapped_column(String(80))
    status: Mapped[str] = mapped_column(String(40), default="attempted", index=True)
    reason_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    command_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    command_digest: Mapped[str | None] = mapped_column(String(64), nullable=True)
    result_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "step_id": self.step_id,
            "plan_id": self.plan_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "operation_id": self.operation_id,
            "status": self.status,
            "reason": self.reason_redacted,
            "command": _loads(self.command_json) or {},
            "command_digest": self.command_digest,
            "result": _loads(self.result_json) or {},
        }


class RepairVerification(Base):
    __tablename__ = "repair_verifications"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    before_session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    after_session_id: Mapped[int] = mapped_column(ForeignKey("diagnostic_sessions.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    verdict: Mapped[str] = mapped_column(String(40), default="inconclusive", index=True)
    summary_json: Mapped[str] = mapped_column(Text)
    comparison_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    limitations_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "repair_record_id": self.repair_record_id,
            "before_session_id": self.before_session_id,
            "after_session_id": self.after_session_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "verdict": self.verdict,
            "summary": _loads(self.summary_json) or {},
            "comparison": _loads(self.comparison_json) or {},
            "evidence": _loads(self.evidence_json) or [],
            "limitations": _loads(self.limitations_json) or [],
        }


class RepairReportArtifact(Base):
    __tablename__ = "repair_reports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(ForeignKey("repair_plans.id"), index=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    format: Mapped[str] = mapped_column(String(10), index=True)
    path: Mapped[str] = mapped_column(Text)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "plan_id": self.plan_id,
            "repair_record_id": self.repair_record_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "format": self.format,
            "path": self.path,
            "checksum_sha256": self.checksum_sha256,
            "metadata": _loads(self.metadata_json) or {},
        }


Index("ix_repair_plan_record_status", RepairPlan.repair_record_id, RepairPlan.status)
Index("ix_repair_preflight_plan_created", RepairPreflight.plan_id, RepairPreflight.created_at)
Index("ix_repair_confirmation_plan_status", RepairConfirmation.plan_id, RepairConfirmation.status)
Index("ix_repair_step_plan_sequence", RepairStepExecution.plan_id, RepairStepExecution.sequence)
Index("ix_repair_rollback_plan_created", RepairRollback.plan_id, RepairRollback.created_at)
Index("ix_repair_verification_plan_created", RepairVerification.plan_id, RepairVerification.created_at)
Index("ix_repair_report_plan_created", RepairReportArtifact.plan_id, RepairReportArtifact.created_at)

__all__ = [
    "RepairConfirmation",
    "RepairPlan",
    "RepairPreflight",
    "RepairReportArtifact",
    "RepairRollback",
    "RepairStepExecution",
    "RepairVerification",
]
