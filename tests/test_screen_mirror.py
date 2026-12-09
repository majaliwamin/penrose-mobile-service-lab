"""Tests for safe, opt-in scrcpy screen mirroring."""
from types import SimpleNamespace

import pytest

from app.services.connectivity.screen_mirror import (
    ScreenMirrorError,
    ScreenMirrorService,
)


class FakeConnectivity:
    class Config:
        @staticmethod
        def tool_paths():
            return {"adb": ""}

    config = Config()

    def __init__(self):
        self.events = []

    def _record(self, action, identity, outcome, **details):
        self.events.append((action, identity, outcome, details))


class FakeProcess:
    def __init__(self, command, **kwargs):
        self.command = command
        self.kwargs = kwargs
        self.returncode = None
        self.terminated = False
        self.killed = False

    def poll(self):
        return self.returncode

    def terminate(self):
        self.terminated = True
        self.returncode = 0

    def wait(self, timeout=None):
        return self.returncode

    def kill(self):
        self.killed = True
        self.returncode = -9


def make_service(monkeypatch, *, adb_output=None):
    connectivity = FakeConnectivity()
    launched = []

    def popen(command, **kwargs):
        process = FakeProcess(command, **kwargs)
        launched.append(process)
        return process

    def run(command, **kwargs):
        return SimpleNamespace(
            returncode=0,
            stdout=adb_output or (
                "List of devices attached\n"
                "192.168.1.118:34135 device product:m13ins model:SM_M135FU\n"
            ),
            stderr="",
        )

    service = ScreenMirrorService(
        connectivity,
        popen=popen,
        run=run,
        which=lambda name: f"C:/Android/{name}.exe",
    )
    return service, connectivity, launched


def test_starts_view_only_mirror_for_existing_authorized_adb_device():
    service, connectivity, launched = make_service(monkeypatch=None)
    result = service.start("192.168.1.118:34135", identity={"actor": "tech", "role": "technician"})

    assert result["running"] is True
    assert result["mode"] == "view_only"
    assert "--no-control" in launched[0].command
    assert launched[0].kwargs["shell"] is False
    assert connectivity.events[0][2] == "started"
    assert "192.168.1.118:34135" not in str(connectivity.events)


def test_control_is_only_enabled_when_explicitly_requested():
    service, _, launched = make_service(monkeypatch=None)
    result = service.start(
        "192.168.1.118:34135",
        allow_control=True,
        identity={"actor": "tech", "role": "technician"},
    )

    assert result["mode"] == "interactive"
    assert "--no-control" not in launched[0].command


def test_rejects_serial_not_in_authorized_adb_device_list():
    service, _, launched = make_service(
        monkeypatch=None,
        adb_output="List of devices attached\n192.168.1.118:34135 unauthorized\n",
    )

    with pytest.raises(ScreenMirrorError, match="not currently authorized"):
        service.start("192.168.1.118:34135")
    assert launched == []


def test_rejects_invalid_serial_before_running_commands():
    service, _, launched = make_service(monkeypatch=None)

    with pytest.raises(ScreenMirrorError, match="valid connected ADB device"):
        service.start("192.168.1.118:34135 & whoami")
    assert launched == []


def test_only_one_mirror_can_run_and_stop_terminates_owned_process():
    service, connectivity, launched = make_service(monkeypatch=None)
    service.start("192.168.1.118:34135")

    with pytest.raises(ScreenMirrorError, match="already running"):
        service.start("192.168.1.118:34135", allow_control=True)

    result = service.stop(identity={"actor": "tech", "role": "technician"})
    assert result["running"] is False
    assert launched[0].terminated is True
    assert connectivity.events[-1][2] == "stopped"


def test_exited_scrcpy_process_is_reported_as_stopped():
    service, _, launched = make_service(monkeypatch=None)
    service.start("192.168.1.118:34135")
    launched[0].returncode = 1

    assert service.status()["running"] is False
