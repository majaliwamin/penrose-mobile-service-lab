"""Phase 10 QA, case-intelligence and compliance persistence models.

All records are additive and link back to existing repair records, Phase 8
diagnostic sessions and Phase 9 workflow records. Notes, reasons and previews
are redacted before persistence. No raw device data or command output is stored
by Phase 10.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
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


class QAReview(Base):
    __tablename__ = "qa_reviews"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("repair_plans.id"), nullable=True, index=True)
    verification_id: Mapped[int | None] = mapped_column(
        ForeignKey("repair_verifications.id"), nullable=True, index=True
    )
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    status: Mapped[str] = mapped_column(String(40), default="pending_qa", index=True)
    checklist_template: Mapped[str] = mapped_column(String(80), default="general")
    evidence_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    reason_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    manual_selection: Mapped[bool] = mapped_column(Boolean, default=False)

    def to_dict(self):
        return {
            "id": self.id,
            "repair_record_id": self.repair_record_id,
            "plan_id": self.plan_id,
            "verification_id": self.verification_id,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "completed_at": _iso(self.completed_at),
            "actor": self.actor,
            "status": self.status,
            "checklist_template": self.checklist_template,
            "evidence": _loads(self.evidence_json) or {},
            "reason": self.reason_redacted,
            "manual_selection": bool(self.manual_selection),
        }


class QAChecklistItem(Base):
    __tablename__ = "qa_checklist_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("qa_reviews.id"), index=True)
    key: Mapped[str] = mapped_column(String(80), index=True)
    prompt: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(80), default="general", index=True)
    status: Mapped[str] = mapped_column(String(20), default="needs_review", index=True)
    required: Mapped[bool] = mapped_column(Boolean, default=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self):
        return {
            "id": self.id,
            "review_id": self.review_id,
            "key": self.key,
            "prompt": self.prompt,
            "category": self.category,
            "status": self.status,
            "required": bool(self.required),
            "evidence_ref": self.evidence_ref,
            "notes": self.notes_redacted,
            "actor": self.actor,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


class QASignoff(Base):
    __tablename__ = "qa_signoffs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("qa_reviews.id"), index=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(40))
    decision: Mapped[str] = mapped_column(String(40), index=True)
    justification_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    digest: Mapped[str] = mapped_column(String(64))

    def to_dict(self):
        return {
            "id": self.id,
            "review_id": self.review_id,
            "repair_record_id": self.repair_record_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "role": self.role,
            "decision": self.decision,
            "justification": self.justification_redacted,
            "evidence_ref": self.evidence_ref,
            "digest": self.digest,
        }


class QADefect(Base):
    __tablename__ = "qa_defects"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("qa_reviews.id"), index=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    severity: Mapped[str] = mapped_column(String(20), index=True)
    reason_redacted: Mapped[str] = mapped_column(Text)
    corrective_action_redacted: Mapped[str] = mapped_column(Text)
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    status: Mapped[str] = mapped_column(String(40), default="open", index=True)
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "review_id": self.review_id,
            "repair_record_id": self.repair_record_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "severity": self.severity,
            "reason": self.reason_redacted,
            "corrective_action": self.corrective_action_redacted,
            "evidence_ref": self.evidence_ref,
            "status": self.status,
            "resolved_at": _iso(self.resolved_at),
        }


class QAOverride(Base):
    __tablename__ = "qa_overrides"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    review_id: Mapped[int] = mapped_column(ForeignKey("qa_reviews.id"), index=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(40))
    previous_status: Mapped[str] = mapped_column(String(40))
    new_status: Mapped[str] = mapped_column(String(40))
    justification_redacted: Mapped[str] = mapped_column(Text)
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "review_id": self.review_id,
            "repair_record_id": self.repair_record_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "role": self.role,
            "previous_status": self.previous_status,
            "new_status": self.new_status,
            "justification": self.justification_redacted,
            "evidence_ref": self.evidence_ref,
        }


class CaseIndex(Base):
    __tablename__ = "case_index"
    __table_args__ = (
        UniqueConstraint("repair_record_id", name="uq_case_index_repair_record"),
        Index("ix_case_index_repair_record_id", "repair_record_id"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    repair_record_id: Mapped[int] = mapped_column(ForeignKey("repair_records.id"))
    plan_id: Mapped[int | None] = mapped_column(ForeignKey("repair_plans.id"), nullable=True, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    actor: Mapped[str] = mapped_column(String(80), default="local-technician")
    reference: Mapped[str] = mapped_column(String(120), index=True)
    manufacturer: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    model: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    codename: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    category: Mapped[str] = mapped_column(String(80), default="unspecified", index=True)
    symptom_tokens_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    finding_tokens_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    action_tokens_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    firmware_metadata_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    source_refs_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    verification_outcome: Mapped[str] = mapped_column(String(40), default="not_run", index=True)
    qa_outcome: Mapped[str] = mapped_column(String(40), default="not_reviewed", index=True)
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)
    digest: Mapped[str] = mapped_column(String(64))

    def to_dict(self):
        return {
            "id": self.id,
            "repair_record_id": self.repair_record_id,
            "plan_id": self.plan_id,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "actor": self.actor,
            "reference": self.reference,
            "manufacturer": self.manufacturer,
            "model": self.model,
            "codename": self.codename,
            "category": self.category,
            "symptoms": _loads(self.symptom_tokens_json) or [],
            "findings": _loads(self.finding_tokens_json) or [],
            "actions": _loads(self.action_tokens_json) or [],
            "firmware_metadata": _loads(self.firmware_metadata_json) or {},
            "source_refs": _loads(self.source_refs_json) or [],
            "verification_outcome": self.verification_outcome,
            "qa_outcome": self.qa_outcome,
            "notes": self.notes_redacted,
            "preview": self.preview_redacted,
            "digest": self.digest,
        }


class CaseFeedback(Base):
    __tablename__ = "case_feedback"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    case_id: Mapped[int] = mapped_column(ForeignKey("case_index.id"), index=True)
    source_case_id: Mapped[int] = mapped_column(ForeignKey("case_index.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    rating: Mapped[str] = mapped_column(String(20), index=True)
    note_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "case_id": self.case_id,
            "source_case_id": self.source_case_id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "rating": self.rating,
            "note": self.note_redacted,
        }


class QualityAuditEvent(Base):
    """Append-only, hash-chained Phase 10 audit events.

    Rows are never updated or deleted. Each row stores the digest of the
    previous row so a local integrity check can detect silent modification.
    """

    __tablename__ = "quality_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80), index=True)
    role: Mapped[str] = mapped_column(String(40), default="unknown")
    repair_record_id: Mapped[int | None] = mapped_column(Integer, nullable=True, index=True)
    action: Mapped[str] = mapped_column(String(120), index=True)
    evidence_ref: Mapped[str | None] = mapped_column(String(255), nullable=True)
    outcome: Mapped[str] = mapped_column(String(40), default="recorded", index=True)
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "timestamp": _iso(self.timestamp),
            "actor": self.actor,
            "role": self.role,
            "repair_record_id": self.repair_record_id,
            "action": self.action,
            "evidence_ref": self.evidence_ref,
            "outcome": self.outcome,
            "details": _loads(self.details_json) or {},
            "prev_hash": self.prev_hash,
            "digest": self.digest,
        }


class ComplianceExport(Base):
    __tablename__ = "compliance_exports"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(40))
    scope_type: Mapped[str] = mapped_column(String(20), index=True)
    scope_value: Mapped[str] = mapped_column(String(255), index=True)
    formats_json: Mapped[str] = mapped_column(Text)
    filters_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    record_counts_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    redaction_acknowledged: Mapped[bool] = mapped_column(Boolean, default=False)
    manifest_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    checksum_sha256: Mapped[str | None] = mapped_column(String(64), nullable=True)
    status: Mapped[str] = mapped_column(String(20), default="completed", index=True)
    error_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "role": self.role,
            "scope_type": self.scope_type,
            "scope_value": self.scope_value,
            "formats": _loads(self.formats_json) or [],
            "filters": _loads(self.filters_json) or {},
            "record_counts": _loads(self.record_counts_json) or {},
            "redaction_acknowledged": bool(self.redaction_acknowledged),
            "manifest": _loads(self.manifest_json) or {},
            "checksum_sha256": self.checksum_sha256,
            "status": self.status,
            "error": self.error_redacted,
        }


Index("ix_qa_review_record_status", QAReview.repair_record_id, QAReview.status)
Index("ix_qa_item_review_status", QAChecklistItem.review_id, QAChecklistItem.status)
Index("ix_case_index_device", CaseIndex.manufacturer, CaseIndex.model, CaseIndex.codename)
Index("ix_case_index_outcomes", CaseIndex.verification_outcome, CaseIndex.qa_outcome)
Index("ix_quality_audit_record_action", QualityAuditEvent.repair_record_id, QualityAuditEvent.action)

__all__ = [
    "CaseFeedback",
    "CaseIndex",
    "ComplianceExport",
    "QAChecklistItem",
    "QADefect",
    "QAOverride",
    "QAReview",
    "QASignoff",
    "QualityAuditEvent",
]
