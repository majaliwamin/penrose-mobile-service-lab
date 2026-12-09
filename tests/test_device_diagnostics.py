"""Regression tests for allowlisted read-only Android device diagnostics."""
from types import SimpleNamespace

import pytest

from app.services.connectivity.device_diagnostics import (
    AndroidDeviceDiagnostics,
    DeviceDiagnosticsError,
)


class FakeRunner:
    @staticmethod
    def locate(name):
        return "adb.exe"


class FakeConnectivity:
    class Config:
        @staticmethod
        def tool_paths():
            return {"adb": ""}

    config = Config()
    usb = SimpleNamespace(runner=SimpleNamespace(runner=FakeRunner()))

    @staticmethod
    def _raw_runner(transport):
        return transport.runner.runner

    def __init__(self):
        self.events = []

    def _record(self, action, identity, outcome, **details):
        self.events.append((action, identity, outcome, details))

    @staticmethod
    def _require(identity, action):
        assert action == "discovery"

    @staticmethod
    def _throttled(identity, action, target):
        assert action == "device_diagnostics"
        assert "192.168.1.118:34135" not in target


def make_service(*, adb_state="device"):
    connectivity = FakeConnectivity()
    commands = []

    def run(command, **kwargs):
        commands.append(command)
        if command[1:] == ["devices", "-l"]:
            output = f"List of devices attached\n192.168.1.118:34135 {adb_state} product:m13 model:SM_M135FU\n"
        elif command[-3:] == ["shell", "getprop", "ro.product.manufacturer"]:
            output = "samsung\n"
        elif command[-3:] == ["shell", "getprop", "ro.product.model"]:
            output = "SM-M135FU\n"
        elif command[-3:] in (
            ["shell", "getprop", "ro.product.device"],
            ["shell", "getprop", "ro.build.product"],
        ):
            output = "m13\n"
        elif command[-3:] == ["shell", "getprop", "ro.build.version.release"]:
            output = "14\n"
        elif command[-3:] == ["shell", "getprop", "ro.build.version.sdk"]:
            output = "34\n"
        elif command[-3:] == ["shell", "getprop", "ro.build.id"]:
            output = "UP1A.231005.007\n"
        elif command[-3:] == ["shell", "getprop", "ro.build.version.security_patch"]:
            output = "2026-10-01\n"
        elif command[-2:] == ["dumpsys", "battery"]:
            output = "  level: 82\n  scale: 100\n  status: 2\n  health: 2\n  plugged: 2\n  voltage: 4200\n  temperature: 285\n"
        elif command[-3:] == ["df", "-k", "/data"]:
            output = "Filesystem 1K-blocks Used Available Use% Mounted on\n/dev/block/dm-40 5000000 2500000 2500000 50% /data\n"
        else:
            output = ""
        return SimpleNamespace(returncode=0, stdout=output, stderr="")

    return AndroidDeviceDiagnostics(connectivity, run=run), connectivity, commands


def test_collects_read_only_device_info_battery_and_storage():
    service, connectivity, commands = make_service()
    report = service.collect("192.168.1.118:34135")

    assert report["read_only"] is True
    assert report["sections"]["device_info"]["manufacturer"] == "samsung"
    assert report["sections"]["device_info"]["android_release"] == "14"
    assert report["sections"]["device_info"]["identification"]["model_family"] == "Galaxy M13"
    assert report["sections"]["device_info"]["identification"]["chipset_family"] is None
    assert report["sections"]["battery"]["level_percent"] == 82
    assert report["sections"]["battery"]["status"] == "charging"
    assert report["sections"]["storage"]["used_percent"] == 50.0
    assert all("shell" in command or command[1] == "devices" for command in commands)
    assert all(command[0] == "adb.exe" for command in commands)
    assert connectivity.events[0][0] == "device_diagnostics"
    assert connectivity.events[0][2] == "completed"
    assert "192.168.1.118:34135" not in str(connectivity.events)


def test_refuses_unauthorised_or_offline_device_before_shell_commands():
    service, connectivity, commands = make_service(adb_state="unauthorized")

    with pytest.raises(DeviceDiagnosticsError, match="approve this computer"):
        service.collect("192.168.1.118:34135")

    assert connectivity.events[-1][2] == "blocked"
    assert len(commands) == 1
    assert commands[0][1:] == ["devices", "-l"]


def test_rejects_arbitrary_shell_injection_in_serial():
    service, _, commands = make_service()

    with pytest.raises(DeviceDiagnosticsError):
        service.collect("192.168.1.118:34135 & whoami")

    assert commands == []


def test_rejects_unlisted_diagnostic_sections():
    service, _, commands = make_service()

    with pytest.raises(DeviceDiagnosticsError, match="Only device_info"):
        service.collect("192.168.1.118:34135", sections=["shell"])

    assert commands == []


def test_rejects_non_list_sections_payload():
    service, _, commands = make_service()

    with pytest.raises(DeviceDiagnosticsError, match="sections must be a list"):
        service.collect("192.168.1.118:34135", sections="battery")

    assert commands == []


def test_supports_individual_sections_without_running_other_queries():
    service, _, commands = make_service()
    report = service.collect("192.168.1.118:34135", sections=["battery"])

    assert set(report["sections"]) == {"battery"}
    assert len(commands) == 2
    assert commands[-1][-2:] == ["dumpsys", "battery"]
