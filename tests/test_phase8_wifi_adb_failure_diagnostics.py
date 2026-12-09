"""Tests for explainable, non-probing Wi-Fi ADB connection failures."""
from app.engines.android_diagnostics.commands import CommandResult
from app.services.connectivity.wifi import (
    WiFiADBTransport,
    classify_wifi_adb_connect_failure,
)
from app.services.diagnostics.adapters import SafeCommandRunner


class FakeRunner:
    def __init__(self, result):
        self.result = result
        self.calls = []

    def run(self, executable, args, timeout=None, input_text=None):
        self.calls.append((executable, tuple(args), timeout, input_text))
        return self.result


def test_classifies_connection_refused_without_claiming_root_cause():
    result = classify_wifi_adb_connect_failure(
        "failed to connect to 192.168.1.20:5555: Connection refused", 1
    )
    assert result["code"] == "connection_refused"
    assert "refused" in result["summary"].lower()
    assert any("wireless debugging" in item.lower() for item in result["checks"])


def test_classifies_timeout_and_network_route_failures():
    assert classify_wifi_adb_connect_failure("connect timed out", 1)["code"] == "connection_timeout"
    assert classify_wifi_adb_connect_failure("No route to host", 1)["code"] == "network_unreachable"


def test_unknown_adb_failure_gets_generic_guidance():
    result = classify_wifi_adb_connect_failure("daemon returned an unusual error", 1)
    assert result["code"] == "adb_connect_failed"
    assert result["checks"]


def test_success_response_has_no_failure_checks():
    result = classify_wifi_adb_connect_failure("connected to 192.168.1.20:5555", 0)
    assert result["code"] == "connected"
    assert result["checks"] == []


def test_transport_returns_structured_diagnosis_without_network_probes():
    fake = FakeRunner(CommandResult(1, "", "failed to connect: Connection timed out"))
    transport = WiFiADBTransport(SafeCommandRunner(fake))
    result = transport.connect("192.168.1.20:5555")

    assert result["success"] is False
    assert result["diagnosis"]["code"] == "connection_timeout"
    assert len(fake.calls) == 1
    assert fake.calls[0][0:2] == ("adb", ("connect", "192.168.1.20:5555"))
