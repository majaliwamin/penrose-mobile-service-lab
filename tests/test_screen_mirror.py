"""Tests for explicit, bounded scrcpy screen-mirroring launches."""
from datetime import UTC, datetime

import pytest

from app.services.connectivity.screen_mirror import (
    ScreenMirrorError,
    ScreenMirrorService,
)


class Endpoint:
    def __init__(self, serial="USB123", transport="usb_adb", state="authorized"):
        self.serial = serial
        self.transport = transport
        self.connection_state = state
        self.last_seen = datetime.now(UTC).isoformat()
        self.device_id = "device-hash"


class Connectivity:
    def __init__(self, endpoint):
        self.endpoints = {(endpoint.transport, endpoint.serial): endpoint}
        self.rbac = self
        self.events = []

    def require_view(self, identity):
        return None

    def require(self, role, permission):
        assert permission == "diagnostics.run"

    def _record(self, *args, **kwargs):
        self.events.append((args, kwargs))


class Process:
    def __init__(self):
        self.terminated = False

    def poll(self):
        return None if not self.terminated else 0

    def terminate(self):
        self.terminated = True

    def wait(self, timeout=None):
        return 0


def test_usb_launch_uses_only_selected_authorised_device_and_disables_control_by_default():
    calls = []
    process = Process()
    service = ScreenMirrorService(
        Connectivity(Endpoint()), popen=lambda args, **kwargs: (calls.append((args, kwargs)) or process),
        which=lambda name: "/tools/scrcpy.exe",
    )
    result = service.start({"role": "technician"}, serial="USB123", mode="usb")
    args, kwargs = calls[0]
    assert result["status"] == "running"
    assert args[:3] == ["/tools/scrcpy.exe", "--serial", "USB123"]
    assert "--no-control" in args
    assert "--no-audio" in args
    assert kwargs["shell"] is False
    assert kwargs["stdin"] is not None
    assert service.status()["video_stream_embedded_in_browser"] is False


def test_wireless_launch_requires_authorised_wifi_adb_endpoint_and_explicit_control_opt_in():
    calls = []
    service = ScreenMirrorService(
        Connectivity(Endpoint("192.0.2.10:5555", "wifi_adb")),
        popen=lambda args, **kwargs: (calls.append(args) or Process()),
        which=lambda name: "/tools/scrcpy",
    )
    service.start({"role": "technician"}, serial="192.0.2.10:5555",
                  mode="wireless", allow_control=True)
    assert "--serial" in calls[0]
    assert "--no-control" not in calls[0]


def test_rejects_unpaired_or_unauthorised_device():
    service = ScreenMirrorService(
        Connectivity(Endpoint(state="unauthorized")),
        popen=lambda *args, **kwargs: pytest.fail("must not launch"),
        which=lambda name: "/tools/scrcpy",
    )
    with pytest.raises(ScreenMirrorError, match="not authorised"):
        service.start({"role": "technician"}, serial="USB123", mode="usb")


def test_rejects_wrong_transport_and_arbitrary_serial():
    service = ScreenMirrorService(
        Connectivity(Endpoint()), popen=lambda *a, **k: pytest.fail("must not launch"),
        which=lambda name: "/tools/scrcpy",
    )
    with pytest.raises(ScreenMirrorError, match="not present"):
        service.start({"role": "technician"}, serial="attacker-input", mode="usb")
    with pytest.raises(ScreenMirrorError, match="not present"):
        service.start({"role": "technician"}, serial="USB123", mode="wireless")


def test_stop_terminates_only_the_managed_scrcpy_process():
    process = Process()
    service = ScreenMirrorService(
        Connectivity(Endpoint()), popen=lambda *a, **k: process,
        which=lambda name: "/tools/scrcpy",
    )
    service.start({"role": "technician"}, serial="USB123", mode="usb")
    result = service.stop({"role": "technician"})
    assert process.terminated is True
    assert result["status"] == "stopped"


def test_missing_scrcpy_reports_actionable_error():
    service = ScreenMirrorService(
        Connectivity(Endpoint()), popen=lambda *a, **k: pytest.fail("must not launch"),
        which=lambda name: None,
    )
    with pytest.raises(ScreenMirrorError, match="not installed"):
        service.start({"role": "technician"}, serial="USB123", mode="usb")
