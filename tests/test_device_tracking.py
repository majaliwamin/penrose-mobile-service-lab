"""Phase 27: owner-bound IMEI registration and carrier request workflow."""
import pytest

from app.core.database import init_db, session_scope
from app.models.identity_email import IdentityEmail
from app.models.security import SecurityUser
from app.services.device_tracking import DeviceTrackingError, DeviceTrackingService

VALID_IMEI = "490154203237518"


def owner(db, username, email):
    init_db(db)
    with session_scope(db) as session:
        user = SecurityUser(
            username=username, display_name_redacted=username, role="technician",
            is_active=True, password_hash="test-hash", password_salt="test-salt",
        )
        session.add(user)
        session.flush()
        session.add(IdentityEmail(user_id=user.id, email=email))
        session.flush()
        return user.id


def test_imei_is_validated_and_never_stored_in_plaintext(tmp_path, monkeypatch):
    monkeypatch.setenv("PENROSE_DEVICE_ID_SECRET", "test-only-secret-with-more-than-32-characters")
    db = tmp_path / "tracking.sqlite3"
    user_id = owner(db, "owner-one", "owner@example.com")
    service = DeviceTrackingService(db)
    record = service.register(
        user_id=user_id, imei=VALID_IMEI, manufacturer="Samsung",
        model="Galaxy M13", sim_slot=1, carrier="airtel_malawi",
    )
    assert record["imei"] == "•••••••••••7518"
    assert record["model"] == "Galaxy M13"
    assert service.list_devices(user_id=user_id)[0]["imei_last4"] == "7518"
    with pytest.raises(DeviceTrackingError, match="15 digits|check digit"):
        service.register(user_id=user_id, imei="12345")


def test_imei_secret_is_required(tmp_path, monkeypatch):
    monkeypatch.delenv("PENROSE_DEVICE_ID_SECRET", raising=False)
    user_id = owner(tmp_path / "tracking.sqlite3", "owner-two", "two@example.com")
    with pytest.raises(DeviceTrackingError, match="PENROSE_DEVICE_ID_SECRET"):
        DeviceTrackingService(tmp_path / "tracking.sqlite3").register(
            user_id=user_id, imei=VALID_IMEI,
        )


def test_only_verified_owner_can_change_device_status_or_request_carrier_help(tmp_path, monkeypatch):
    monkeypatch.setenv("PENROSE_DEVICE_ID_SECRET", "test-only-secret-with-more-than-32-characters")
    db = tmp_path / "tracking.sqlite3"
    first = owner(db, "owner-three", "three@example.com")
    second = owner(db, "owner-four", "four@example.com")
    service = DeviceTrackingService(db)
    device = service.register(user_id=first, imei=VALID_IMEI, carrier="tnm")
    with pytest.raises(DeviceTrackingError, match="not found"):
        service.set_status(user_id=second, device_id=device["id"], status="lost")
    lost = service.set_status(user_id=first, device_id=device["id"], status="lost")
    assert lost["status"] == "lost"
    request = service.prepare_carrier_request(
        user_id=first, device_id=device["id"], reason="stolen_device",
    )
    assert request["status"] == "prepared"
    assert "Penrose has not contacted the carrier" in request["next_step"]
    assert service.list_carrier_requests(user_id=first)[0]["id"] == request["id"]


def test_registration_requires_verified_email(tmp_path, monkeypatch):
    monkeypatch.setenv("PENROSE_DEVICE_ID_SECRET", "test-only-secret-with-more-than-32-characters")
    db = tmp_path / "tracking.sqlite3"
    init_db(db)
    with session_scope(db) as session:
        user = SecurityUser(
            username="unverified", display_name_redacted="unverified", role="technician",
            is_active=True, password_hash="test-hash", password_salt="test-salt",
        )
        session.add(user)
        session.flush()
        user_id = user.id
    service = DeviceTrackingService(db)
    with pytest.raises(DeviceTrackingError, match="verify an email"):
        service.register(user_id=user_id, imei=VALID_IMEI)

def test_carrier_request_lifecycle_requires_ordered_operator_updates(tmp_path, monkeypatch):
    monkeypatch.setenv("PENROSE_DEVICE_ID_SECRET", "test-only-secret-with-more-than-32-characters")
    db = tmp_path / "carrier-lifecycle.sqlite3"
    user_id = owner(db, "carrier-owner", "carrier@example.com")
    service = DeviceTrackingService(db)
    device = service.register(user_id=user_id, imei=VALID_IMEI, carrier="airtel_malawi")
    service.set_status(user_id=user_id, device_id=device["id"], status="lost")
    request = service.prepare_carrier_request(user_id=user_id, device_id=device["id"])
    with pytest.raises(DeviceTrackingError, match="operator reference"):
        service.update_carrier_request(request_id=request["id"], status="submitted_to_operator")
    submitted = service.update_carrier_request(
        request_id=request["id"], status="submitted_to_operator",
        operator_reference="AIRTEL-CASE-123",
    )
    assert submitted["status"] == "submitted_to_operator"
    with pytest.raises(DeviceTrackingError, match="invalid carrier request transition"):
        service.update_carrier_request(request_id=request["id"], status="closed")
    received = service.update_carrier_request(
        request_id=request["id"], status="response_received",
        response_summary="Operator acknowledged the request; follow-up pending.",
    )
    assert received["status"] == "response_received"
    closed = service.update_carrier_request(request_id=request["id"], status="closed")
    assert closed["status"] == "closed"


def test_operator_update_route_extracts_request_id_and_requires_admin():
    from app.api.routes.device_tracking import DeviceTrackingRoutes

    class TrackingStub:
        def update_carrier_request(self, **kwargs):
            return kwargs

    class RouteHarness(DeviceTrackingRoutes):
        device_tracking = TrackingStub()

        def _identity(self, body=None, permission=None, legacy_enforce=False):
            if permission == "user.manage":
                return {"actor": "admin"}
            return {"user_id": 7}

    route = RouteHarness()
    status, payload = route._post_device_tracking(
        "/api/tracking/carrier-requests/37/operator-update",
        {"status": "submitted_to_operator", "operator_reference": "TNM-CASE-37"},
    )
    assert status == 200
    assert payload["request"]["request_id"] == 37
    assert payload["updated_by"] == "admin"

