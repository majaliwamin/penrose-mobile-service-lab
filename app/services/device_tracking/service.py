"""Owner-authorized IMEI registry and carrier-assistance request workflow."""
from __future__ import annotations

import hashlib
import hmac
import os
import re
from datetime import UTC, datetime

from app.core.database import get_session, init_db, session_scope
from app.core.logging import get_logger
from app.models.device_tracking import CarrierTraceRequest, TrackedDevice
from app.models.identity_email import IdentityEmail

_log = get_logger("device_tracking")
_ALLOWED_CARRIERS = {"airtel_malawi", "tnm", "other"}
_ALLOWED_DEVICE_STATES = {"active", "lost", "stolen", "recovered"}
_ALLOWED_REQUEST_STATES = {"prepared", "submitted_to_operator", "response_received", "closed"}


class DeviceTrackingError(ValueError):
    """Invalid or unauthorized device-tracking operation."""


def _normalise_imei(value):
    raw = re.sub(r"[\s-]", "", str(value or ""))
    if not re.fullmatch(r"\d{15}", raw):
        raise DeviceTrackingError("IMEI must contain exactly 15 digits")
    total = 0
    for index, char in enumerate(reversed(raw)):
        digit = int(char)
        if index % 2 == 1:
            digit *= 2
            if digit > 9:
                digit -= 9
        total += digit
    if total % 10:
        raise DeviceTrackingError("IMEI check digit is invalid")
    return raw


class DeviceTrackingService:
    """Store only keyed IMEI digests and records owned by verified accounts."""

    def __init__(self, db_path=None, *, audit=None):
        self.db_path = db_path
        self.audit = audit
        init_db(db_path)

    def _digest(self, imei):
        secret = os.environ.get("PENROSE_DEVICE_ID_SECRET", "")
        if len(secret) < 32:
            raise DeviceTrackingError(
                "IMEI registration is unavailable: configure PENROSE_DEVICE_ID_SECRET with at least 32 characters"
            )
        return hmac.new(secret.encode(), imei.encode(), hashlib.sha256).hexdigest()

    @staticmethod
    def _owner(session, user_id):
        if not user_id:
            raise DeviceTrackingError("an authenticated account is required")
        verified = session.query(IdentityEmail).filter(
            IdentityEmail.user_id == int(user_id),
            IdentityEmail.verified_at.is_not(None),
        ).first()
        if verified is None:
            raise DeviceTrackingError("verify an email address on this Penrose account before registering a device")
        return int(user_id)

    @staticmethod
    def _public_device(row):
        return {
            "id": row.id,
            "imei": f"•••••••••••{row.imei_last4}",
            "imei_last4": row.imei_last4,
            "sim_slot": row.sim_slot,
            "manufacturer": row.manufacturer,
            "model": row.model,
            "carrier": row.carrier,
            "status": row.status,
            "last_checkin_at": row.last_checkin_at.isoformat() if row.last_checkin_at else None,
            "created_at": row.created_at.isoformat() if row.created_at else None,
        }

    def register(self, *, user_id, imei, sim_slot=1, manufacturer="", model="", carrier="unknown"):
        normalised = _normalise_imei(imei)
        digest = self._digest(normalised)
        try:
            slot = int(sim_slot)
        except (TypeError, ValueError) as exc:
            raise DeviceTrackingError("SIM slot must be 1 or 2") from exc
        if slot not in (1, 2):
            raise DeviceTrackingError("SIM slot must be 1 or 2")
        carrier = str(carrier or "unknown").strip().lower()
        if carrier not in _ALLOWED_CARRIERS and carrier != "unknown":
            raise DeviceTrackingError("carrier must be Airtel Malawi, TNM, Other or unknown")
        with session_scope(self.db_path) as session:
            owner = self._owner(session, user_id)
            existing = session.query(TrackedDevice).filter_by(imei_digest=digest).first()
            if existing:
                if existing.owner_user_id != owner:
                    raise DeviceTrackingError("this IMEI is already registered to another account")
                return self._public_device(existing)
            row = TrackedDevice(
                owner_user_id=owner, imei_digest=digest, imei_last4=normalised[-4:],
                sim_slot=slot, manufacturer=str(manufacturer or "")[:80],
                model=str(model or "")[:100], carrier=carrier,
                consent_at=datetime.now(UTC),
            )
            session.add(row)
            session.flush()
            result = self._public_device(row)
        self._audit_event("device.imei.registered", user_id, result["id"])
        return result

    def list_devices(self, *, user_id):
        with get_session(self.db_path) as session:
            owner = self._owner(session, user_id)
            rows = session.query(TrackedDevice).filter_by(owner_user_id=owner).order_by(TrackedDevice.created_at.desc()).all()
            return [self._public_device(row) for row in rows]

    def set_status(self, *, user_id, device_id, status):
        status = str(status or "").strip().lower()
        if status not in _ALLOWED_DEVICE_STATES:
            raise DeviceTrackingError("status must be active, lost, stolen or recovered")
        with session_scope(self.db_path) as session:
            owner = self._owner(session, user_id)
            row = session.query(TrackedDevice).filter_by(id=int(device_id), owner_user_id=owner).first()
            if row is None:
                raise DeviceTrackingError("registered device not found")
            row.status = status
            row.updated_at = datetime.now(UTC)
            session.flush()
            result = self._public_device(row)
        self._audit_event(f"device.status.{status}", user_id, device_id)
        return result

    def prepare_carrier_request(self, *, user_id, device_id, reason="lost_device"):
        reason = str(reason or "lost_device").strip().lower()
        if reason not in {"lost_device", "stolen_device", "ownership_or_blocking_query"}:
            raise DeviceTrackingError("unsupported carrier request reason")
        with session_scope(self.db_path) as session:
            owner = self._owner(session, user_id)
            device = session.query(TrackedDevice).filter_by(id=int(device_id), owner_user_id=owner).first()
            if device is None:
                raise DeviceTrackingError("registered device not found")
            if device.carrier not in _ALLOWED_CARRIERS:
                raise DeviceTrackingError("select the device's carrier before preparing a carrier request")
            request = CarrierTraceRequest(
                device_id=device.id, owner_user_id=owner, carrier=device.carrier,
                reason=reason, status="prepared",
            )
            session.add(request)
            session.flush()
            result = {
                "id": request.id, "device_id": request.device_id,
                "carrier": request.carrier, "reason": request.reason,
                "status": request.status,
                "next_step": "Submit this request through the carrier's official customer-care or law-enforcement process. Penrose has not contacted the carrier.",
            }
        self._audit_event("carrier.trace_request.prepared", user_id, result["id"])
        return result

    def list_carrier_requests(self, *, user_id):
        with get_session(self.db_path) as session:
            owner = self._owner(session, user_id)
            rows = session.query(CarrierTraceRequest).filter_by(owner_user_id=owner).order_by(CarrierTraceRequest.created_at.desc()).all()
            return [{
                "id": row.id, "device_id": row.device_id, "carrier": row.carrier,
                "reason": row.reason, "status": row.status,
                "operator_reference": row.operator_reference,
                "response_summary": row.response_summary,
                "created_at": row.created_at.isoformat() if row.created_at else None,
            } for row in rows]


    def update_carrier_request(self, *, request_id, status, operator_reference="", response_summary=""):
        """Record a carrier response after an authorized operator interaction.

        This records workflow metadata only; it does not query a carrier network.
        """
        status = str(status or "").strip().lower()
        if status not in {"submitted_to_operator", "response_received", "closed"}:
            raise DeviceTrackingError(
                "operator status must be submitted_to_operator, response_received or closed"
            )
        reference = str(operator_reference or "").strip()[:120]
        summary = str(response_summary or "").strip()[:1000]
        if status == "submitted_to_operator" and not reference:
            raise DeviceTrackingError("an operator reference is required when marking a request submitted")
        if status == "response_received" and not summary:
            raise DeviceTrackingError("a brief non-sensitive response summary is required")
        with session_scope(self.db_path) as session:
            row = session.query(CarrierTraceRequest).filter_by(id=int(request_id)).first()
            if row is None:
                raise DeviceTrackingError("carrier request not found")
            allowed = {
                "prepared": {"submitted_to_operator", "closed"},
                "submitted_to_operator": {"response_received", "closed"},
                "response_received": {"closed"},
                "closed": set(),
            }
            if status not in allowed.get(row.status, set()):
                raise DeviceTrackingError(
                    f"invalid carrier request transition: {row.status} to {status}"
                )
            row.status = status
            if reference:
                row.operator_reference = reference
            if summary:
                row.response_summary = summary
            row.updated_at = datetime.now(UTC)
            session.flush()
            result = {
                "id": row.id, "device_id": row.device_id, "carrier": row.carrier,
                "reason": row.reason, "status": row.status,
                "operator_reference": row.operator_reference,
                "response_summary": row.response_summary,
            }
        self._audit_event("carrier.trace_request.operator_update", row.owner_user_id, request_id)
        return result

    def _audit_event(self, action, user_id, target_id):
        if self.audit:
            try:
                self.audit.record(
                    action, actor=str(user_id), role="device_owner",
                    target_type="tracked_device", target_id=str(target_id),
                    outcome="success",
                )
            except Exception as exc:  # noqa: BLE001 - audit failure must not expose IMEI
                _log.warning("device tracking audit event could not be recorded: %s", type(exc).__name__)
