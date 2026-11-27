"""Append-only, hash-chained audit trail for Phase 10 decisions and exports.

The Phase 7/8/9 ``AuditService`` is unchanged: this module adds a separate
Phase 10 chain so QA signoffs, reopens, overrides, compliance exports and case
feedback are independently verifiable. No API is provided to update or delete
a row; correcting a mistake requires appending a new annotation event.
"""

import hashlib
import json
from datetime import UTC, datetime

from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import redact_value

from .redaction_service import safe_text

GENESIS = "0" * 64


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _iso_ts(value):
    """Normalise SQLite-naive datetimes to an explicit UTC string for hashing."""
    if not value:
        return ""
    text = value.isoformat()
    if "+" not in text and not text.endswith("Z"):
        text += "+00:00"
    return text


def _chain_material(previous, timestamp, actor, role, repair_record_id,
                    action, evidence_ref, outcome, details_json):
    return "|".join(
        str(part or "")
        for part in (
            previous, timestamp, actor, role, repair_record_id,
            action, evidence_ref, outcome, details_json,
        )
    )


class QualityAuditService:
    """Append-only audit log with per-row SHA-256 hash chaining."""

    def __init__(self, db_path=None):
        self.db_path = db_path

    def record(self, action, *, actor="local-user", role="unknown",
               repair_record_id=None, evidence_ref=None, outcome="recorded",
               **details):
        actor = safe_text(actor or "local-user", 80)
        role = safe_text(role or "unknown", 40)
        action = safe_text(action or "action", 120)
        outcome = safe_text(outcome or "recorded", 40)
        evidence_ref = safe_text(evidence_ref, 255) if evidence_ref else None
        details_json = _dumps(redact_value(details))
        with session_scope(self.db_path) as session:
            from app.models.quality import QualityAuditEvent

            last = (
                session.query(QualityAuditEvent)
                .order_by(QualityAuditEvent.id.desc()).first()
            )
            previous = last.digest if last else GENESIS
            # Timestamp is assigned by the database default on flush; build the
            # row first, flush, then compute the digest from persisted values.
            row = QualityAuditEvent(
                timestamp=datetime.now(UTC),
                actor=actor,
                role=role,
                repair_record_id=repair_record_id,
                action=action,
                evidence_ref=evidence_ref,
                outcome=outcome,
                details_json=details_json,
                prev_hash=previous,
                digest=GENESIS,
            )
            session.add(row)
            session.flush()
            timestamp = _iso_ts(row.timestamp)
            material = _chain_material(
                previous, timestamp, actor, role, repair_record_id,
                action, evidence_ref, outcome, details_json,
            )
            row.digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            result = row.to_dict()
        return result

    def annotate(self, audit_id, correction, *, actor="local-user", role="unknown",
                 repair_record_id=None, evidence_ref=None):
        """Append a correction annotation; never mutate the original event."""
        return self.record(
            "quality.audit_annotation",
            actor=actor,
            role=role,
            repair_record_id=repair_record_id,
            evidence_ref=evidence_ref or f"quality_audit:{audit_id}",
            outcome="appended",
            corrected_event_id=audit_id,
            correction=correction,
        )

    def list_events(self, repair_record_id=None, limit=200):
        with get_session(self.db_path) as session:
            from app.models.quality import QualityAuditEvent

            query = session.query(QualityAuditEvent)
            if repair_record_id is not None:
                query = query.filter_by(repair_record_id=int(repair_record_id))
            rows = query.order_by(QualityAuditEvent.id).limit(limit).all()
            return [row.to_dict() for row in rows]

    def verify_chain(self):
        """Recompute every digest; report the first broken link, if any."""
        with get_session(self.db_path) as session:
            from app.models.quality import QualityAuditEvent

            rows = session.query(QualityAuditEvent).order_by(QualityAuditEvent.id).all()
        expected_previous = GENESIS
        for row in rows:
            timestamp = _iso_ts(row.timestamp)
            material = _chain_material(
                expected_previous, timestamp, row.actor, row.role,
                row.repair_record_id, row.action, row.evidence_ref,
                row.outcome, row.details_json,
            )
            digest = hashlib.sha256(material.encode("utf-8")).hexdigest()
            if row.prev_hash != expected_previous or row.digest != digest:
                return {
                    "status": "failed",
                    "verified_count": 0,
                    "event_count": len(rows),
                    "broken_event_id": row.id,
                    "reason": "Stored digest does not match recomputed chain value.",
                }
            expected_previous = row.digest
        return {
            "status": "verified" if rows else "empty",
            "verified_count": len(rows),
            "event_count": len(rows),
            "broken_event_id": None,
            "reason": "Hash chain recomputed from genesis." if rows else "No Phase 10 audit events recorded.",
        }


__all__ = ["GENESIS", "QualityAuditService"]
