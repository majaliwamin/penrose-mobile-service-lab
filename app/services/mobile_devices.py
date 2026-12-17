"""Owner-scoped, consent-based mobile device pairing and location ingestion."""

import hashlib
import secrets
from datetime import UTC, datetime, timedelta

from app.core.database import init_db, session_scope
from app.models.identity_email import IdentityEmail
from app.models.mobile_device import MobileLocationReport, RegisteredMobileDevice
from app.models.security import SecurityUser


def _hash(value):
    return hashlib.sha256(value.encode("utf-8")).hexdigest()


def _utc(value):
    if value and value.tzinfo is None:
        return value.replace(tzinfo=UTC)
    return value


class MobileDeviceService:
    def __init__(self, db_path=None):
        self.db_path = db_path
        init_db(db_path)

    @staticmethod
    def _device(row):
        return {
            "id": row.id, "device_name": row.device_name,
            "manufacturer": row.manufacturer, "model": row.model,
            "android_version": row.android_version, "paired": bool(row.paired_at),
            "revoked": bool(row.revoked_at), "created_at": row.created_at.isoformat(),
            "last_seen_at": row.last_seen_at.isoformat() if row.last_seen_at else None,
            "location": ({
                "latitude": row.last_latitude, "longitude": row.last_longitude,
                "accuracy_m": row.last_accuracy_m,
                "recorded_at": row.location_recorded_at.isoformat() if row.location_recorded_at else None,
            } if row.last_latitude is not None else None),
        }

    def register(self, identity, device_name="Android device"):
        user_id = int(identity["user_id"])
        with session_scope(self.db_path) as db:
            user = db.get(SecurityUser, user_id)
            verified = db.query(IdentityEmail).filter_by(user_id=user_id).first()
            if not user or not user.is_active or not verified or not verified.verified_at:
                raise PermissionError("A verified email account is required to register a phone.")
            code = secrets.token_hex(5).upper()
            row = RegisteredMobileDevice(
                owner_user_id=user_id, device_name=(str(device_name).strip()[:120] or "Android device"),
                pairing_code_hash=_hash(code), pairing_expires_at=datetime.now(UTC) + timedelta(minutes=10),
            )
            db.add(row)
            db.flush()
            result = self._device(row)
            result.update({"pairing_code": code, "pairing_expires_at": row.pairing_expires_at.isoformat()})
            return result

    def pair(self, code, manufacturer="", model="", android_version=""):
        if not isinstance(code, str) or len(code.strip()) != 10:
            raise ValueError("A valid ten-character pairing code is required.")
        with session_scope(self.db_path) as db:
            row = db.query(RegisteredMobileDevice).filter_by(pairing_code_hash=_hash(code.strip().upper())).with_for_update().first()
            now = datetime.now(UTC)
            expiry = _utc(row.pairing_expires_at) if row else None
            if not row or row.revoked_at or row.paired_at or not expiry or expiry <= now:
                raise PermissionError("Pairing code is invalid, expired, already used, or revoked.")
            token = secrets.token_urlsafe(36)
            row.agent_token_hash = _hash(token)
            row.pairing_code_hash = None
            row.pairing_expires_at = None
            row.paired_at = now
            row.manufacturer = str(manufacturer)[:80]
            row.model = str(model)[:80]
            row.android_version = str(android_version)[:40]
            row.last_seen_at = now
            return {"device_id": row.id, "agent_token": token, "message": "Phone paired. Store this token securely; it will not be shown again."}

    def report(self, token, latitude, longitude, accuracy_m=None, recorded_at=None):
        if not isinstance(token, str) or len(token) < 30:
            raise PermissionError("A valid device agent token is required.")
        lat, lon = float(latitude), float(longitude)
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            raise ValueError("Latitude or longitude is outside valid geographic bounds.")
        accuracy = float(accuracy_m) if accuracy_m is not None else None
        if accuracy is not None and not (0 <= accuracy <= 100000):
            raise ValueError("Location accuracy must be between 0 and 100000 metres.")
        when = datetime.now(UTC)
        if recorded_at:
            when = datetime.fromisoformat(str(recorded_at).replace("Z", "+00:00"))
            if when.tzinfo is None:
                when = when.replace(tzinfo=UTC)
            if when > datetime.now(UTC) + timedelta(minutes=5):
                raise ValueError("Location timestamp cannot be in the future.")
        with session_scope(self.db_path) as db:
            row = db.query(RegisteredMobileDevice).filter_by(agent_token_hash=_hash(token)).with_for_update().first()
            if not row or row.revoked_at or not row.paired_at:
                raise PermissionError("This phone is not paired or its access has been revoked.")
            row.last_latitude, row.last_longitude = lat, lon
            row.last_accuracy_m, row.location_recorded_at = accuracy, when
            row.last_seen_at = datetime.now(UTC)
            db.add(MobileLocationReport(device_id=row.id, latitude=lat, longitude=lon, accuracy_m=accuracy, recorded_at=when))
            return {"accepted": True, "device_id": row.id, "recorded_at": when.isoformat()}

    def list_for_owner(self, identity):
        with session_scope(self.db_path) as db:
            rows = db.query(RegisteredMobileDevice).filter_by(owner_user_id=int(identity["user_id"])).order_by(RegisteredMobileDevice.created_at.desc()).all()
            return {"devices": [self._device(row) for row in rows]}

    def revoke(self, identity, device_id):
        with session_scope(self.db_path) as db:
            row = db.query(RegisteredMobileDevice).filter_by(id=int(device_id), owner_user_id=int(identity["user_id"])).first()
            if not row:
                raise ValueError("Registered phone was not found.")
            row.revoked_at = datetime.now(UTC)
            row.agent_token_hash = None
            row.pairing_code_hash = None
            row.pairing_expires_at = None
            return {"revoked": True, "device_id": row.id}
