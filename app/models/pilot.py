"""Phase 14 pilot validation, feedback and release-candidate persistence.

All free-text fields are redacted before storage. Evidence rows retain only
references, digests and short redacted previews; validation never stores raw
device output, credentials, personal messages, location history or media.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import DateTime, ForeignKey, Index, Integer, String, Text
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


class ValidationPlan(Base):
    __tablename__ = "validation_plans"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    title: Mapped[str] = mapped_column(String(160), nullable=False)
    scope: Mapped[str] = mapped_column(String(80), nullable=False)
    release_candidate: Mapped[str] = mapped_column(String(80), nullable=False)
    template: Mapped[str] = mapped_column(String(80), default="generic", nullable=False)
    description_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    created_by: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "title": self.title, "scope": self.scope,
            "release_candidate": self.release_candidate, "template": self.template,
            "description": self.description_redacted, "status": self.status,
            "created_by": self.created_by, "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


class ValidationRun(Base):
    __tablename__ = "validation_runs"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("validation_plans.id"), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="draft", nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False, index=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    signed_off_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    summary_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    unresolved_risks_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    environment_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "plan_id": self.plan_id, "status": self.status,
            "actor": self.actor, "started_at": _iso(self.started_at),
            "signed_off_at": _iso(self.signed_off_at),
            "summary": self.summary_redacted,
            "unresolved_risks": self.unresolved_risks_redacted,
            "environment": _loads(self.environment_json) or {},
            "evidence_ref": self.evidence_ref,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }


class ValidationItem(Base):
    __tablename__ = "validation_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("validation_runs.id"), nullable=False, index=True)
    plan_id: Mapped[int] = mapped_column(Integer, ForeignKey("validation_plans.id"), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    category: Mapped[str] = mapped_column(String(80), default="general", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="not_run", nullable=False, index=True)
    evidence_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    observed_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    notes_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    reason_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    limitations_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    environment_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    case_type: Mapped[str] = mapped_column(String(60), default="", nullable=False, index=True)
    case_id: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    regression_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "run_id": self.run_id, "plan_id": self.plan_id,
            "title": self.title, "category": self.category, "status": self.status,
            "evidence_ref": self.evidence_ref, "observed": self.observed_redacted,
            "notes": self.notes_redacted, "reason": self.reason_redacted,
            "limitations": self.limitations_redacted,
            "environment": _loads(self.environment_json) or {}, "actor": self.actor,
            "case_type": self.case_type, "case_id": self.case_id,
            "regression_ref": self.regression_ref,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }


class ValidationEvidence(Base):
    __tablename__ = "validation_evidence"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    run_id: Mapped[int] = mapped_column(Integer, ForeignKey("validation_runs.id"), nullable=False, index=True)
    item_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("validation_items.id"), nullable=True, index=True)
    artifact_type: Mapped[str] = mapped_column(String(60), default="reference", nullable=False)
    reference_redacted: Mapped[str] = mapped_column(String(240), nullable=False)
    sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    source: Mapped[str] = mapped_column(String(120), default="technician", nullable=False)
    captured_by: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    preview_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "run_id": self.run_id, "item_id": self.item_id,
            "artifact_type": self.artifact_type, "reference": self.reference_redacted,
            "sha256": self.sha256, "source": self.source,
            "captured_by": self.captured_by, "preview": self.preview_redacted,
            "created_at": _iso(self.created_at),
        }


class PilotFeedbackItem(Base):
    __tablename__ = "pilot_feedback_items"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_type: Mapped[str] = mapped_column(String(60), default="pilot", nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(String(160), default="", nullable=False, index=True)
    rating: Mapped[str] = mapped_column(String(40), default="not_helpful", nullable=False, index=True)
    severity: Mapped[str] = mapped_column(String(30), default="medium", nullable=False, index=True)
    note_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="technician", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False, index=True)
    case_id: Mapped[str] = mapped_column(String(120), default="", nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "source_type": self.source_type, "source_id": self.source_id,
            "rating": self.rating, "severity": self.severity, "note": self.note_redacted,
            "actor": self.actor, "role": self.role, "status": self.status,
            "case_id": self.case_id, "created_at": _iso(self.created_at),
        }


class FeedbackDisposition(Base):
    __tablename__ = "feedback_dispositions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    feedback_id: Mapped[int] = mapped_column(Integer, ForeignKey("pilot_feedback_items.id"), nullable=False, index=True)
    feedback_type: Mapped[str] = mapped_column(String(60), default="pilot_feedback", nullable=False)
    validation_item_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("validation_items.id"), nullable=True, index=True)
    blocker_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("release_blockers.id"), nullable=True, index=True)
    disposition: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    rationale_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="technician", nullable=False)
    regression_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    audit_event_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)

    def to_dict(self):
        return {
            "id": self.id, "feedback_id": self.feedback_id,
            "feedback_type": self.feedback_type,
            "validation_item_id": self.validation_item_id, "blocker_id": self.blocker_id,
            "disposition": self.disposition, "rationale": self.rationale_redacted,
            "actor": self.actor, "role": self.role,
            "regression_ref": self.regression_ref,
            "audit_event_id": self.audit_event_id, "created_at": _iso(self.created_at),
        }


class ReleaseBlocker(Base):
    __tablename__ = "release_blockers"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    source_type: Mapped[str] = mapped_column(String(60), default="validation", nullable=False, index=True)
    source_id: Mapped[str] = mapped_column(String(160), default="", nullable=False, index=True)
    title_redacted: Mapped[str] = mapped_column(String(200), nullable=False)
    severity: Mapped[str] = mapped_column(String(30), default="medium", nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False, index=True)
    rationale_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    role: Mapped[str] = mapped_column(String(40), default="technician", nullable=False)
    scope: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    waiver_actor: Mapped[str] = mapped_column(String(120), default="", nullable=False)
    waiver_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    waiver_justification_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    waiver_scope: Mapped[str] = mapped_column(String(160), default="", nullable=False)
    regression_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "source_type": self.source_type, "source_id": self.source_id,
            "title": self.title_redacted, "severity": self.severity, "status": self.status,
            "rationale": self.rationale_redacted, "actor": self.actor, "role": self.role,
            "scope": self.scope, "waiver_actor": self.waiver_actor,
            "waiver_at": _iso(self.waiver_at),
            "waiver_justification": self.waiver_justification_redacted,
            "waiver_scope": self.waiver_scope, "regression_ref": self.regression_ref,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }


class ReleaseGateResult(Base):
    __tablename__ = "release_gate_results"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    manifest_id: Mapped[int | None] = mapped_column(Integer, ForeignKey("release_manifests.id"), nullable=True, index=True)
    name: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(30), nullable=False, index=True)
    detail_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    checked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "manifest_id": self.manifest_id, "name": self.name,
            "status": self.status, "detail": self.detail_redacted,
            "evidence_ref": self.evidence_ref, "checked_at": _iso(self.checked_at),
            "actor": self.actor,
        }


class ReleaseManifest(Base):
    __tablename__ = "release_manifests"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    label: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    app_version: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    schema_version: Mapped[str] = mapped_column(String(80), default="unknown", nullable=False)
    git_commit: Mapped[str] = mapped_column(String(80), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="generated", nullable=False, index=True)
    generated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    generated_by: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    document_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    checksum_sha256: Mapped[str] = mapped_column(String(64), default="", nullable=False, index=True)
    gate_summary_json: Mapped[str] = mapped_column(Text, default="{}", nullable=False)
    blocker_count: Mapped[int] = mapped_column(Integer, default=0, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "label": self.label, "app_version": self.app_version,
            "schema_version": self.schema_version, "git_commit": self.git_commit,
            "status": self.status, "generated_at": _iso(self.generated_at),
            "generated_by": self.generated_by, "document": _loads(self.document_json) or {},
            "checksum_sha256": self.checksum_sha256,
            "gate_summary": _loads(self.gate_summary_json) or {},
            "blocker_count": int(self.blocker_count or 0),
        }


class KnownLimitation(Base):
    __tablename__ = "known_limitations"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    version: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    title_redacted: Mapped[str] = mapped_column(String(200), nullable=False)
    detail_redacted: Mapped[str] = mapped_column(Text, default="", nullable=False)
    evidence_ref: Mapped[str] = mapped_column(String(240), default="", nullable=False)
    status: Mapped[str] = mapped_column(String(30), default="open", nullable=False, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user", nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, nullable=False, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now, nullable=False)

    def to_dict(self):
        return {
            "id": self.id, "version": self.version, "title": self.title_redacted,
            "detail": self.detail_redacted, "evidence_ref": self.evidence_ref,
            "status": self.status, "actor": self.actor,
            "created_at": _iso(self.created_at), "updated_at": _iso(self.updated_at),
        }


Index("ix_validation_runs_plan_status", ValidationRun.plan_id, ValidationRun.status)
Index("ix_validation_items_run_status", ValidationItem.run_id, ValidationItem.status)
Index("ix_validation_items_case", ValidationItem.case_type, ValidationItem.case_id)
Index("ix_validation_evidence_run_item", ValidationEvidence.run_id, ValidationEvidence.item_id)
Index("ix_feedback_dispositions_feedback_disposition", FeedbackDisposition.feedback_id, FeedbackDisposition.disposition)
Index("ix_release_blockers_status_severity", ReleaseBlocker.status, ReleaseBlocker.severity)
Index("ix_release_gates_manifest_status", ReleaseGateResult.manifest_id, ReleaseGateResult.status)
Index("ix_known_limitations_version_status", KnownLimitation.version, KnownLimitation.status)

__all__ = [
    "FeedbackDisposition", "KnownLimitation", "PilotFeedbackItem", "ReleaseBlocker",
    "ReleaseGateResult", "ReleaseManifest", "ValidationEvidence", "ValidationItem",
    "ValidationPlan", "ValidationRun",
]
