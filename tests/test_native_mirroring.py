"""Tests for Penrose-native mirroring session policy and lifecycle."""

from datetime import UTC, datetime

import pytest

from app.services.connectivity.native_mirroring import (
    NativeMirroringError,
    NativeMirroringService,
)


class Endpoint:
    serial = "USB-TEST-1"
    transport = "usb_adb"
    connection_state = "authorized"
    last_seen = datetime.now(UTC).isoformat()
    device_id = "device-safe-id"


class RBAC:
    def require(self, role, permission):
        assert permission == "diagnostics.run"


class Connectivity:
    def __init__(self):
        self.endpoints = {("usb_adb", Endpoint.serial): Endpoint()}
        self.rbac = RBAC()
        self.events = []

    def require_view(self, identity):
        return None

    def _record(self, *args, **kwargs):
        self.events.append((args, kwargs))


def identity():
    return {"actor": "tech-1", "role": "technician"}


def test_requires_explicit_customer_consent():
    service = NativeMirroringService(Connectivity())
    with pytest.raises(NativeMirroringError, match="consent"):
        service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                      customer_consent=False)


def test_session_is_view_only_by_default_and_does_not_claim_video():
    service = NativeMirroringService(Connectivity())
    result = service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                           customer_consent=True)
    assert result["state"] == "created"
    assert result["control_enabled"] is False
    assert result["video_available"] is False
    assert result["stream_state"] == "waiting_for_penrose_gateway"
    assert len(result["gateway_token"]) >= 32


def test_gateway_token_is_one_time_and_session_transitions_to_streaming():
    service = NativeMirroringService(Connectivity())
    result = service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                           customer_consent=True)
    attached = service.attach_gateway(
        identity(), session_id=result["session_id"], gateway_id="gateway-1",
        token=result["gateway_token"],
    )
    assert attached["state"] == "gateway_connected"
    assert attached["video_available"] is False
    with pytest.raises(NativeMirroringError, match="authentication"):
        service.attach_gateway(
            identity(), session_id=result["session_id"], gateway_id="gateway-2",
            token=result["gateway_token"],
        )
    live = service.mark_streaming(
        identity(), session_id=result["session_id"], gateway_id="gateway-1"
    )
    assert live["state"] == "streaming"
    assert live["video_available"] is True


def test_only_one_session_can_be_active_and_stop_closes_it():
    service = NativeMirroringService(Connectivity())
    result = service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                           customer_consent=True)
    with pytest.raises(NativeMirroringError, match="already active"):
        service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                      customer_consent=True)
    stopped = service.stop(identity(), session_id=result["session_id"])
    assert stopped["state"] == "stopped"
    assert stopped["video_available"] is False


def test_wrong_gateway_cannot_mark_session_live():
    service = NativeMirroringService(Connectivity())
    result = service.start(identity(), serial=Endpoint.serial, transport="usb_adb",
                           customer_consent=True)
    service.attach_gateway(identity(), session_id=result["session_id"],
                           gateway_id="gateway-1", token=result["gateway_token"])
    with pytest.raises(NativeMirroringError, match="does not own"):
        service.mark_streaming(identity(), session_id=result["session_id"],
                               gateway_id="gateway-2")
