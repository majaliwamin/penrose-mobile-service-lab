import json
from typing import Any

from app.core.database import get_session
from app.core.logging import get_logger
from app.models.audit import AuditEvent

_log = get_logger("audit")


class AuditService:
    """Append-only audit trail for firmware import and comparison actions."""

    def __init__(self, db_path=None):
        self.db_path = db_path

    def record(self, action, entity_type, entity_id=None, actor="local-user", **details):
        payload = json.dumps(details, ensure_ascii=False, sort_keys=True, default=str)
        with get_session(self.db_path) as session:
            event = AuditEvent(
                action=action,
                entity_type=entity_type,
                entity_id=str(entity_id) if entity_id is not None else None,
                actor=actor,
                details_json=payload,
            )
            session.add(event)
            session.commit()
            event_id = event.id
        _log.info(
            "audit event recorded",
            extra={"action": action, "entity_type": entity_type, "entity_id": str(entity_id) if entity_id is not None else None},
        )
        return event_id

    def recent(self, limit=50):
        with get_session(self.db_path) as session:
            events = (
                session.query(AuditEvent)
                .order_by(AuditEvent.timestamp.desc())
                .limit(limit)
                .all()
            )
            return [self._to_dict(event) for event in events]

    @staticmethod
    def _to_dict(event: AuditEvent) -> dict[str, Any]:
        return {
            "id": event.id,
            "timestamp": event.timestamp.isoformat() if event.timestamp else None,
            "action": event.action,
            "entity_type": event.entity_type,
            "entity_id": event.entity_id,
            "actor": event.actor,
            "details": json.loads(event.details_json) if event.details_json else {},
        }
