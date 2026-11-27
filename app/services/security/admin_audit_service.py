"""Append-only, hash-chained audit trail for Phase 11 security actions.

This is a separate chain from Phase 10's QA audit. Historical rows are never
updated or deleted; a mistake is corrected by appending an annotation event.
"""

import hashlib
import json
from datetime import UTC, datetime

from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import redact_value, snippet

GENESIS = "0" * 64

PHASE14_AUDIT_ACTIONS = frozenset({
    "pilot.plan_created", "pilot.run_started", "pilot.item_added",
    "pilot.result_recorded", "pilot.evidence_attached", "pilot.run_signed_off",
    "pilot.feedback_recorded", "pilot.feedback_linked", "pilot.blocker_created",
    "pilot.blocker_resolved", "pilot.blocker_waived", "pilot.limitation_added",
    "release.gates_evaluated", "release.manifest_generated",
    "release.export_generated", "release.package_verified", "release.blocked",
    "release.manifest_signed", "release.signature_verified", "release.signature_failed",
    "maintenance.job_created", "maintenance.job_enabled", "maintenance.job_disabled",
    "maintenance.run_started", "maintenance.run_completed", "maintenance.run_failed",
    "maintenance.run_skipped",
})

_SENSITIVE_KEYS = {
    "password", "current_password", "new_password", "password_hash", "token",
    "session_token", "access_token", "refresh_token", "secret", "secret_value",
    "api_key", "authorization", "cookie", "private_key", "credential",
    "credentials", "raw_token", "raw_password",
}


def _scrub(value, *, key=None):
    """Mask any value stored under a sensitive key before it reaches JSON."""
    if key is not None and str(key).strip().lower().replace("-", "_") in _SENSITIVE_KEYS:
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(item_key): _scrub(item, key=item_key) for item_key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [_scrub(item) for item in value]
    return redact_value(value)


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _safe(value, limit=160):
    return snippet(value, limit=limit)


def _iso_ts(value):
    if not value:
        return ""
    text = value.isoformat()
    if "+" not in text and not text.endswith("Z"):
        text += "+00:00"
    return text


def _chain_material(previous, timestamp, actor, role, action, target_type,
                    target_id, outcome, evidence_ref, details_json):
    return "|".join(
        str(part or "")
        for part in (
            previous, timestamp, actor, role, action, target_type,
            target_id, outcome, evidence_ref, details_json,
        )
    )


class AdminAuditService:
    """Append-only audit log with per-row SHA-256 hash chaining."""

    def __init__(self, db_path=None):
        self.db_path = db_path

    def record(self, action, *, actor="local-user", role="system", target_type="",
               target_id="", outcome="recorded", evidence_ref="", **details):
        timestamp = datetime.now(UTC)
        actor = _safe(actor or "local-user", 120)
        role = _safe(role or "system", 40)
        action = _safe(action or "action", 120)
        target_type = _safe(target_type, 80)
        target_id = _safe(target_id, 120)
        outcome = _safe(outcome or "recorded", 40)
        evidence_ref = _safe(evidence_ref, 240)
        details_json = _dumps(_scrub(details))
        with session_scope(self.db_path) as session:
            from app.models.security import SecurityAuditEvent

            last = (
                session.query(SecurityAuditEvent)
                .order_by(SecurityAuditEvent.id.desc())
                .first()
            )
            previous = last.digest if last else GENESIS
            row = SecurityAuditEvent(
                timestamp=timestamp,
                actor=actor,
                role=role,
                action=action,
                target_type=target_type,
                target_id=target_id,
                outcome=outcome,
                evidence_ref=evidence_ref,
                details_json=details_json,
                prev_hash=previous,
                digest=GENESIS,
            )
            session.add(row)
            session.flush()
            material = _chain_material(
                previous, _iso_ts(row.timestamp), actor, role, action,
                target_type, target_id, outcome, evidence_ref, details_json,
            )
            row.digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            result = row.to_dict()
        return result

    def record_lifecycle(self, action, *, actor, role, target_type, target_id,
                         outcome, evidence_ref="", **details):
        """Append a Phase 14 lifecycle event with mandatory actor/outcome context."""
        if action not in PHASE14_AUDIT_ACTIONS:
            raise ValueError(f"unknown Phase 14 audit action: {action}")
        if not str(actor or "").strip():
            raise ValueError("audit actor is required")
        if not str(outcome or "").strip():
            raise ValueError("audit outcome is required")
        return self.record(
            action,
            actor=actor,
            role=role,
            target_type=target_type,
            target_id=target_id,
            outcome=outcome,
            evidence_ref=evidence_ref,
            **details,
        )

    def annotate(self, event_id, correction, *, actor="local-user", role="system",
                 evidence_ref=""):
        """Append a correction; never mutate the original event."""
        return self.record(
            "security.audit_annotation",
            actor=actor,
            role=role,
            target_type="security_audit_event",
            target_id=str(event_id),
            outcome="appended",
            evidence_ref=evidence_ref or f"security_audit:{event_id}",
            corrected_event_id=event_id,
            correction=correction,
        )

    def list_events(self, *, action=None, outcome=None, actor=None, limit=200,
                    target_type=None):
        with get_session(self.db_path) as session:
            from app.models.security import SecurityAuditEvent

            query = session.query(SecurityAuditEvent)
            if action:
                query = query.filter(SecurityAuditEvent.action.like(f"%{_safe(action, 80)}%"))
            if outcome:
                query = query.filter_by(outcome=_safe(outcome, 40))
            if actor:
                query = query.filter(SecurityAuditEvent.actor.like(f"%{_safe(actor, 80)}%"))
            if target_type:
                query = query.filter_by(target_type=_safe(target_type, 80))
            rows = query.order_by(SecurityAuditEvent.id).limit(int(limit)).all()
            return [row.to_dict() for row in rows]

    def verify_chain(self):
        with get_session(self.db_path) as session:
            from app.models.security import SecurityAuditEvent

            rows = session.query(SecurityAuditEvent).order_by(SecurityAuditEvent.id).all()
        expected_previous = GENESIS
        for row in rows:
            material = _chain_material(
                expected_previous, _iso_ts(row.timestamp), row.actor, row.role,
                row.action, row.target_type, row.target_id, row.outcome,
                row.evidence_ref, row.details_json,
            )
            digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            if row.prev_hash != expected_previous or row.digest != digest:
                return {
                    "status": "failed",
                    "event_count": len(rows),
                    "verified_count": 0,
                    "broken_event_id": row.id,
                    "reason": "Stored digest does not match recomputed chain value.",
                }
            expected_previous = row.digest
        return {
            "status": "verified" if rows else "empty",
            "event_count": len(rows),
            "verified_count": len(rows),
            "broken_event_id": None,
            "reason": "Hash chain recomputed from genesis." if rows else "No Phase 11 audit events recorded.",
        }


__all__ = ["GENESIS", "PHASE14_AUDIT_ACTIONS", "AdminAuditService"]
