"""Tests for the isolated, loopback-only workstation Device Agent."""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from app.device_agent.server import build_device_agent_server, validate_loopback_host
from app.device_agent.service import DeviceAgentService
from app.engines.android_diagnostics.commands import CommandResult

TOKEN = "test-device-agent-token-that-is-at-least-32-chars"


class FakeRunner:
    def __init__(self):
        self.calls = []

    def locate(self, executable):
        return True

    def resolve(self, executable):
        return f"mock:{executable}", "mock", ""

    def run(self, executable, args, timeout=None, input_text=None):
        call = (executable, tuple(args))
        self.calls.append(call)
        if call == ("adb", ("devices", "-l")):
            return CommandResult(
                0,
                "List of devices attached\nUSB111\tdevice product:pixel model:Pixel_8\n",
                "",
            )
        if call == ("fastboot", ("devices",)):
            return CommandResult(0, "", "")
        return CommandResult(1, "", "unexpected command")


def request(url, *, token=TOKEN, method="GET"):
    headers = {}
    if token is not None:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def running_agent():
    runner = FakeRunner()
    service = DeviceAgentService(runner=runner)
    server = build_device_agent_server(
        "127.0.0.1", 0, token=TOKEN, service=service
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}", runner
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_device_agent_only_accepts_loopback_addresses():
    assert validate_loopback_host("127.0.0.1") == "127.0.0.1"
    assert validate_loopback_host("::1") == "::1"
    for address in ("0.0.0.0", "192.168.1.10", "localhost", ""):
        with pytest.raises(ValueError):
            validate_loopback_host(address)


def test_device_agent_requires_long_token_and_valid_port():
    with pytest.raises(ValueError, match="32 characters"):
        build_device_agent_server(token="short")
    with pytest.raises(ValueError, match="port"):
        build_device_agent_server(port=70000, token=TOKEN)


def test_device_agent_health_requires_authentication(running_agent):
    base, _runner = running_agent
    assert request(base + "/health", token=None)[0] == 401
    status, payload = request(base + "/health")
    assert status == 200
    assert payload["status"] == "ok"


def test_device_agent_capabilities_are_read_only(running_agent):
    base, _runner = running_agent
    status, payload = request(base + "/v1/capabilities")
    assert status == 200
    assert payload["read_only"] is True
    assert payload["mutating_operations"] is False
    assert payload["screen_capture"] is False


def test_device_agent_discovery_masks_serial_and_uses_safe_commands(running_agent):
    base, runner = running_agent
    status, payload = request(base + "/v1/devices")
    assert status == 200
    assert payload["count"] == 1
    assert "USB111" not in json.dumps(payload)
    assert payload["devices"][0]["transport"] == "usb_adb"
    assert all(
        (exe, args) in {
            ("adb", ("devices", "-l")),
            ("fastboot", ("devices",)),
        }
        for exe, args in runner.calls
    )


def test_device_agent_rejects_unknown_paths_and_mutating_methods(running_agent):
    base, _runner = running_agent
    assert request(base + "/not-an-endpoint")[0] == 404
    assert request(base + "/v1/devices", method="POST")[0] == 405
