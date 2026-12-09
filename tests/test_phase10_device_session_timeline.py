"""Phase 10 device freshness and session timeline tests."""

from datetime import UTC, datetime, timedelta

from app.services.connectivity.models import DeviceEndpoint
from app.services.connectivity.service import ConnectivityWorkspaceService


class _AllowRBAC:
    """Allow only the expected administrator view permission in unit tests."""

    @staticmethod
    def require(role, permission):
        assert role == "administrator"
        assert permission == "diagnostics.view"


def _endpoint(*, state="authorized", seen=None, notes=None):
    return DeviceEndpoint(
        serial="PRIVATE-DEVICE-SERIAL",
        transport="usb_adb",
        connection_state=state,
        endpoint="PRIVATE-DEVICE-SERIAL",
        discovery_source="adb devices -l",
        last_seen=seen or datetime.now(UTC).isoformat(),
        notes=list(notes or []),
    )


def test_freshness_classifies_age_without_claiming_disconnection():
    now = datetime.now(UTC)
    fresh = _endpoint(seen=(now - timedelta(seconds=30)).isoformat())
    aging = _endpoint(seen=(now - timedelta(seconds=180)).isoformat())
    stale = _endpoint(seen=(now - timedelta(seconds=600)).isoformat())

    assert ConnectivityWorkspaceService._freshness(fresh, now=now)["status"] == "fresh"
    assert ConnectivityWorkspaceService._freshness(aging, now=now)["status"] == "aging"
    result = ConnectivityWorkspaceService._freshness(stale, now=now)
    assert result["status"] == "stale"
    assert "does not prove" in result["meaning"]


def test_failed_discovery_marks_freshness_stale_even_for_recent_observation():
    item = _endpoint(notes=[
        "Latest discovery failed; this connection state may be stale."
    ])
    result = ConnectivityWorkspaceService._freshness(item)
    assert result["status"] == "stale"


def test_session_timeline_is_bounded_redacted_and_process_local():
    service = object.__new__(ConnectivityWorkspaceService)
    service.endpoints = {("usb_adb", "PRIVATE-DEVICE-SERIAL"): _endpoint()}
    service._session_events = []
    service._session_last_states = {}
    service.rbac = _AllowRBAC()

    service._capture_session_observations()
    timeline = service.session_timeline(identity={"role": "administrator"}, limit=10)

    assert timeline["scope"] == "current_application_session"
    assert timeline["persistent"] is False
    assert timeline["event_count"] == 1
    event = timeline["events"][0]
    assert event["event"] == "observed"
    assert event["connection_state"] == "authorized"
    assert "PRIVATE-DEVICE-SERIAL" not in str(timeline)
    assert "endpoint_masked" in event


def test_session_timeline_records_state_transitions_and_caps_history():
    service = object.__new__(ConnectivityWorkspaceService)
    service.endpoints = {("usb_adb", "PRIVATE-DEVICE-SERIAL"): _endpoint()}
    service._session_events = []
    service._session_last_states = {}
    service.rbac = _AllowRBAC()

    service._capture_session_observations()
    service.endpoints[("usb_adb", "PRIVATE-DEVICE-SERIAL")].connection_state = "offline"
    service._capture_session_observations()

    assert service._session_events[-1]["event"] == "state_changed"
    for _ in range(510):
        service._capture_session_observations()
    assert len(service._session_events) == 500
    assert len(service.session_timeline(identity={"role": "administrator"}, limit=1000)["events"]) == 200
