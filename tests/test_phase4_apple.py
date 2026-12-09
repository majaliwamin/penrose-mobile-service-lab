"""Tests for read-only Apple device identification."""
from types import SimpleNamespace

from app.engines.android_diagnostics.commands import CommandResult
from app.services.connectivity.apple import assess_apple_devices
from app.services.connectivity.service import ConnectivityWorkspaceService

UDID = "00008030-001C195E0E91802E"


class FakeAppleRunner:
    def __init__(self, *, available=True, missing_keys=()):
        self.available = available
        self.missing_keys = set(missing_keys)
        self.calls = []

    def resolve(self, executable):
        if executable in {"idevice_id", "ideviceinfo"} and self.available:
            return executable + ".exe", "configured", ""
        return None, "unavailable", "not installed"

    def run(self, executable, args, timeout=None):
        self.calls.append((executable, tuple(args), timeout))
        if args == ["-l"]:
            return CommandResult(0, UDID + "\\ninvalid-id\\n", "")
        key = args[-1]
        if key in self.missing_keys:
            return CommandResult(1, "", "not available")
        values = {
            "ProductType": "iPhone14,5",
            "ProductVersion": "17.6.1",
            "BuildVersion": "21G93",
            "ProductName": "iPhone",
            "HardwareModel": "D17AP",
            "CPUArchitecture": "arm64",
            "DeviceClass": "iPhone",
        }
        return CommandResult(0, values.get(key, "") + "\\n", "")


def test_reads_allowlisted_metadata_and_maps_known_iphone():
    runner = FakeAppleRunner()
    result = assess_apple_devices(runner)
    assert result["status"] == "detected"
    device = result["devices"][0]
    assert device["model"] == "iPhone 13"
    assert device["ios_version"] == "17.6.1"
    assert device["read_only"] is True
    assert UDID not in str(result)
    assert all(call[0] in {"idevice_id.exe", "ideviceinfo.exe"} for call in runner.calls)
    assert runner.calls[1][0] == "ideviceinfo.exe"
    assert runner.calls[0][1] == ("-l",)
    assert len(runner.calls) == 1 + 7


def test_unknown_product_type_is_not_guessed():
    runner = FakeAppleRunner()
    original = runner.run

    def run(executable, args, timeout=None):
        if args[-1:] == ["ProductType"]:
            return CommandResult(0, "iPhone99,99\\n", "")
        return original(executable, args, timeout)

    runner.run = run
    result = assess_apple_devices(runner)
    assert result["devices"][0]["model"] is None
    assert result["devices"][0]["model_status"] == "unknown_product_type"


def test_tool_unavailable_is_reported_without_process_execution():
    runner = FakeAppleRunner(available=False)
    result = assess_apple_devices(runner)
    assert result["status"] == "tool_unavailable"
    assert runner.calls == []


def test_partial_metadata_remains_visible_and_reports_missing_fields():
    runner = FakeAppleRunner(missing_keys={"HardwareModel"})
    result = assess_apple_devices(runner)
    device = result["devices"][0]
    assert device["connection_state"] == "partially_identified"
    assert "HardwareModel" in device["metadata_fields_unavailable"]


def test_no_device_identifier_is_returned_even_for_multiple_rows():
    runner = FakeAppleRunner()
    result = assess_apple_devices(runner)
    assert result["devices"][0]["identifier"] == "[REDACTED]"
    assert UDID not in repr(result)


def test_connectivity_service_exposes_apple_diagnostics(tmp_path):
    runner = FakeAppleRunner()
    usb = SimpleNamespace(runner=SimpleNamespace(runner=runner))
    service = ConnectivityWorkspaceService(tmp_path / "apple.sqlite3", usb=usb)
    result = service.apple_diagnostics({"actor": "test-admin", "role": "administrator"})
    assert result["status"] == "detected"
    assert result["devices"][0]["model"] == "iPhone 13"
