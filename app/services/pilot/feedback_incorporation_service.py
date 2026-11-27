"""Phase 14 pilot feedback incorporation.

Feedback is stored redacted and linked to validation items, release blockers or
regression references. Phase 10 case feedback remains readable as a source but
is never mutated by Phase 14.
"""

from typing import ClassVar

from app.core.database import get_session, session_scope
from app.models.pilot import (
    FeedbackDisposition,
    PilotFeedbackItem,
    ReleaseBlocker,
    ValidationItem,
)
from app.models.quality import CaseFeedback
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.rbac_service import RBACService

from .common import (
    DISPOSITIONS,
    FEEDBACK_RATINGS,
    FEEDBACK_SEVERITIES,
    identity_context,
    redact,
    require_choice,
    require_text,
)


class FeedbackIncorporationService:
    ACTION_PERMISSIONS: ClassVar[dict[str, str]] = {
        "view": "pilot.view",
        "record": "pilot.run",
        "link": "pilot.signoff",
    }

    def __init__(self, db_path=None, *, audit=None, rbac=None, validation=None):
        self.db_path = db_path
        self.audit = audit or AdminAuditService(db_path)
        self.rbac = rbac or RBACService(db_path)
        self.validation = validation

    def _require(self, identity, action):
        permission = self.ACTION_PERMISSIONS[action]
        actor, role = identity_context(identity)
        try:
            self.rbac.require(role, permission)
        except PermissionError:
            self._audit(
                "release.blocked", actor=actor, role=role, target_type=action,
                target_id="", outcome="permission_denied", permission=permission,
            )
            raise
        return actor, role

    def _audit(self, action, *, actor, role, target_type, target_id, outcome,
               evidence_ref="", **details):
        return self.audit.record_lifecycle(
            action, actor=actor, role=role, target_type=target_type,
            target_id=str(target_id), outcome=outcome, evidence_ref=evidence_ref,
            **details,
        )

    def record_feedback(self, *, source_type="pilot", source_id, rating,
                        severity="medium", note="", case_id="", identity=None):
        actor, role = self._require(identity, "record")
        source_type = require_text(source_type, "source_type", 60)
        source_id = require_text(source_id, "source_id", 160)
        rating = require_choice(rating, FEEDBACK_RATINGS, "rating")
        severity = require_choice(severity, FEEDBACK_SEVERITIES, "severity")
        with session_scope(self.db_path) as session:
            row = PilotFeedbackItem(
                source_type=source_type, source_id=source_id, rating=rating,
                severity=severity, note_redacted=redact(note, 2000),
                actor=actor, role=role, case_id=redact(case_id, 120),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.feedback_recorded", actor=actor, role=role,
            target_type="pilot_feedback", target_id=result["id"], outcome=rating,
            evidence_ref=f"pilot_feedback:{result['id']}", severity=severity,
        )
        return result

    def list_feedback(self, *, source_type=None, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            pilot_rows = session.query(PilotFeedbackItem)
            if source_type:
                pilot_rows = pilot_rows.filter(PilotFeedbackItem.source_type == source_type)
            items = [
                {**row.to_dict(), "origin": "phase14"}
                for row in pilot_rows.order_by(PilotFeedbackItem.id.desc()).all()
            ]
            case_rows = session.query(CaseFeedback).order_by(CaseFeedback.id.desc()).all()
            items.extend(
                {
                    "id": row.id, "source_type": "case_feedback",
                    "source_id": str(row.case_id), "rating": row.rating,
                    "severity": "unspecified", "note": row.to_dict().get("note", ""),
                    "actor": row.actor, "role": "phase10", "status": "informational",
                    "case_id": str(row.case_id), "created_at": row.to_dict().get("created_at"),
                    "origin": "phase10",
                }
                for row in case_rows
            )
        return items

    def link_feedback(self, feedback_id, *, disposition, validation_item_id=None,
                      blocker_id=None, rationale="", regression_ref="",
                      identity=None):
        actor, role = self._require(identity, "link")
        disposition = require_choice(disposition, DISPOSITIONS, "disposition")
        validation_item_id = int(validation_item_id) if validation_item_id else None
        blocker_id = int(blocker_id) if blocker_id else None
        with session_scope(self.db_path) as session:
            feedback = session.get(PilotFeedbackItem, feedback_id)
            if feedback is None:
                raise ValueError(f"pilot feedback {feedback_id} was not found")
            if validation_item_id and session.get(ValidationItem, validation_item_id) is None:
                raise ValueError(f"validation item {validation_item_id} was not found")
            if blocker_id and session.get(ReleaseBlocker, blocker_id) is None:
                raise ValueError(f"release blocker {blocker_id} was not found")
            row = FeedbackDisposition(
                feedback_id=feedback_id, feedback_type=feedback.source_type,
                validation_item_id=validation_item_id, blocker_id=blocker_id,
                disposition=disposition, rationale_redacted=redact(rationale, 2000),
                regression_ref=redact(regression_ref, 240), actor=actor, role=role,
            )
            session.add(row)
            session.flush()
            if disposition in {"incorporated", "deferred"}:
                feedback.status = disposition
            result = row.to_dict()
        self._audit(
            "pilot.feedback_linked", actor=actor, role=role,
            target_type="feedback_disposition", target_id=result["id"],
            outcome=disposition, evidence_ref=f"pilot_feedback:{feedback_id}",
            validation_item_id=validation_item_id, blocker_id=blocker_id,
        )
        return result

    def list_dispositions(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            return [
                row.to_dict() for row in session.query(FeedbackDisposition)
                .order_by(FeedbackDisposition.id.desc()).all()
            ]

    def export_rows(self):
        """Unauthenticated internal data for release packages."""
        with get_session(self.db_path) as session:
            feedback = session.query(PilotFeedbackItem).all()
            dispositions = session.query(FeedbackDisposition).all()
            case_feedback = session.query(CaseFeedback).all()
        return {
            "feedback": [row.to_dict() for row in feedback],
            "dispositions": [row.to_dict() for row in dispositions],
            "case_feedback_count": len(case_feedback),
        }

    def evidence_summary(self):
        data = self.export_rows()
        statuses = {}
        for row in data["feedback"]:
            statuses[row["status"]] = statuses.get(row["status"], 0) + 1
        return {
            "pilot_feedback": len(data["feedback"]),
            "case_feedback": data["case_feedback_count"],
            "dispositions": len(data["dispositions"]),
            "status_counts": statuses,
        }

    def snapshot(self, identity=None):
        self._require(identity, "view")
        return {
            **self.export_rows(),
            "summary": self.evidence_summary(),
            "safety": "Feedback notes are redacted before storage; Phase 10 case feedback is read-only here.",
        }


__all__ = ["FeedbackIncorporationService"]
