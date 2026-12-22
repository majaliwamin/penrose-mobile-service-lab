"""Tests for the remote private-network ADB connection service."""

from __future__ import annotations

import json
import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.services.connectivity.remote import (
    RemoteAccessError,
    RemoteAccessService,
    default_cache_path,
    format_endpoint,
    load_port_cache,
    mask_ip,
    parse_tailscale_status,
    probe_ports,
    save_port_cache,
    scan_allowed,
)

STATUS = {
    "Self": {"HostName": "workstation", "TailscaleIPs": ["100.101.102.103", "fd7a::1"]},
    "Peer": {
        "a": {
            "HostName": "pixel",
            "DNSName": "pixel.tailnet.ts.net.",
            "OS": "android",
            "Online": True,
            "TailscaleIPs": ["100.101.102.104"],
        },
        "b": {
            "HostName": "laptop",
            "DNSName": "laptop.tailnet.ts.net.",
            "OS": "windows",
            "Online": False,
            "TailscaleIPs": ["100.101.102.105"],
        },
    },
}


@pytest.fixture(autouse=True)
def _tmp_data_dir(tmp_path, monkeypatch):
    """Keep the saved port file out of the real data folder."""
    monkeypatch.setenv("PENROSE_DATA_DIR", str(tmp_path / "data"))
    return tmp_path


class FakeRBAC:
    def __init__(self):
        self.checked = []

    def require(self, role, permission):
        self.checked.append((role, permission))


class FakeRunner:
    def __init__(self, devices=""):
        self.devices = devices

    def run(self, executable, args, timeout=None):
        return SimpleNamespace(stdout=self.devices, stderr="", returncode=0)


class FakeConnectivity:
    def __init__(self, devices="", connect_ok=True):
        self.rbac = FakeRBAC()
        self.records = []
        self.config = SimpleNamespace(discovery_timeout_seconds=5)
        self.wifi = SimpleNamespace(runner=FakeRunner(devices))
        self.connect_ok = connect_ok
        self.calls = []

    def _identity(self, identity=None):
        return {"role": "technician", "actor": "tech"}

    def _record(self, action, identity, outcome, *, target_id="", **details):
        self.records.append(
            {"action": action, "outcome": outcome, "target": target_id, **details}
        )

    def audit_blocked(self, identity=None, action="view", reason=""):
        self.records.append({"action": action, "outcome": "blocked", "reason": reason})

    def connect(self, identity=None, endpoint=None):
        self.calls.append(("connect", endpoint))
        return {"success": self.connect_ok, "detail": "" if self.connect_ok else "no"}

    def pair(self, identity=None, endpoint=None, pairing_code=None):
        self.calls.append(("pair", endpoint))
        return {"success": True, "detail": ""}


def test_tailscale_status_is_parsed_and_published():
    parsed = parse_tailscale_status(json.dumps(STATUS))
    assert parsed["self"] == {
        "name": "workstation", "ip": "100.101.102.103", "online": True,
    }
    assert [peer["name"] for peer in parsed["peers"]] == ["pixel", "laptop"]
    assert parsed["peers"][0]["android"] is True
    assert parsed["peers"][0]["ip_masked"] == "100.101.\u2022.\u2022"


def test_broken_status_json_is_empty_not_an_error():
    assert parse_tailscale_status("not json") == {"self": None, "peers": []}


def test_mask_ip_hides_the_host_part():
    assert mask_ip("192.168.1.118") == "192.168.\u2022.\u2022"
    assert mask_ip("") == ""


def test_format_endpoint_validates_and_brackets_ipv6():
    assert format_endpoint("100.101.102.104", 43095) == "100.101.102.104:43095"
    assert format_endpoint("fd7a::2", 5555) == "[fd7a::2]:5555"
    with pytest.raises(ValueError):
        format_endpoint("bad host", 5555)


def test_port_search_is_limited_to_private_addresses():
    assert scan_allowed("100.101.102.104") is True
    assert scan_allowed("192.168.1.118") is True
    assert scan_allowed("8.8.8.8") is False


def test_probe_ports_finds_a_local_listener():
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        port = listener.getsockname()[1]
        assert probe_ports("127.0.0.1", start=port, end=port + 1, timeout=0.5) == [port]


def test_connect_uses_a_given_port_without_a_search():
    connectivity = FakeConnectivity(devices="List of devices attached\n127.0.0.1:43111\tdevice\n")
    service = RemoteAccessService(connectivity, probe=lambda host, **kwargs: pytest.fail("no search"))
    result = service.connect(endpoint="127.0.0.1:43111")
    assert result["success"] is True
    assert result["endpoint_masked"].endswith(":43111")
    assert connectivity.calls == [("connect", "127.0.0.1:43111")]
    assert connectivity.records[-1]["action"] == "remote.connect"


def test_connect_reports_failure_when_adb_says_no():
    connectivity = FakeConnectivity(devices="List of devices attached\n", connect_ok=False)
    service = RemoteAccessService(
        connectivity, probe=lambda host, **kwargs: [43095], handshake=lambda host, port: False,
    )
    result = service.connect(endpoint="127.0.0.1:43095")
    assert result["success"] is False
    assert "No ADB port answered" in service.connect(endpoint="127.0.0.1")["detail"]


def test_connect_without_port_searches_then_connects():
    connectivity = FakeConnectivity(devices="List of devices attached\n10.0.0.5:40001\tdevice\n")
    service = RemoteAccessService(
        connectivity, probe=lambda host, **kwargs: [40000, 40001],
        handshake=lambda host, port: port == 40001,
    )
    result = service.connect(endpoint="10.0.0.5")
    assert result["success"] is True
    assert result["port"] == 40001


def test_public_address_is_refused_with_a_clear_message():
    connectivity = FakeConnectivity()
    service = RemoteAccessService(connectivity, probe=lambda host, **kwargs: [])
    with pytest.raises(RemoteAccessError) as error:
        service.connect(endpoint="8.8.8.8")
    assert "private addresses" in str(error.value)


def test_missing_peer_selection_is_refused():
    connectivity = FakeConnectivity()
    service = RemoteAccessService(connectivity, probe=lambda host, **kwargs: [])
    with pytest.raises(RemoteAccessError):
        service.connect()


def test_status_reports_setup_steps_when_tailscale_is_missing():
    connectivity = FakeConnectivity()
    service = RemoteAccessService(connectivity, which=lambda: "")
    status = service.status()
    assert status["available"] is False
    assert status["peers"] == []
    assert status["setup"]
    assert connectivity.records == []


def test_known_port_is_tried_before_any_search():
    connectivity = FakeConnectivity(devices="List of devices attached\n10.0.0.5:40001\tdevice\n")
    service = RemoteAccessService(
        connectivity, probe=lambda host, **kwargs: pytest.fail("no search"),
        handshake=lambda host, port: True,
    )
    service._ports["10.0.0.5"] = 40001
    result = service.connect(endpoint="10.0.0.5")
    assert result["success"] is True
    assert connectivity.calls == [("connect", "10.0.0.5:40001")]


def test_search_budget_gives_up_with_a_clear_message():
    connectivity = FakeConnectivity(devices="List of devices attached\n")

    def probe(host, deadline=None, report=None):
        if deadline is None:
            pytest.fail("the search needs a deadline")
        if report:
            report(3000, 31000, True)
        return []

    service = RemoteAccessService(
        connectivity, probe=probe, handshake=lambda host, port: False,
    )
    result = service.connect(endpoint="10.0.0.5", budget_seconds=5)
    assert result["success"] is False
    assert "ran out of time" in result["detail"]
    assert result["scan"]["gave_up"] is True

    state = service.progress()
    assert state["active"] is False
    assert "Nothing answered" in state["message"]
    assert "3,000" in state["message"]


def test_progress_reports_the_ports_checked():
    connectivity = FakeConnectivity(devices="List of devices attached\n")

    def probe(host, deadline=None, report=None):
        if report:
            report(1500, 31000, False)
        return []

    service = RemoteAccessService(
        connectivity, probe=probe, handshake=lambda host, port: False,
    )
    service.connect(endpoint="10.0.0.5")
    state = service.progress()
    assert state["phase"] == "failed"
    assert state["percent"] == 0
    assert "1,500" in state["message"]


def test_pair_uses_the_six_digit_code_and_never_stores_it():
    connectivity = FakeConnectivity(devices="List of devices attached\n10.0.0.5:40002\tdevice\n")
    service = RemoteAccessService(
        connectivity, probe=lambda host, **kwargs: [40001, 40002],
        handshake=lambda host, port: port == 40002,
    )
    result = service.pair(endpoint="10.0.0.5", pairing_code="123456")
    assert result["success"] is True
    assert ("pair", "10.0.0.5:40001") in connectivity.calls
    assert "123456" not in json.dumps(connectivity.records, default=str)


def test_the_remembered_port_survives_a_restart(tmp_path):
    cache = tmp_path / "remote_ports.json"
    devices = "List of devices attached\n10.0.0.5:43095\tdevice\n"
    first = FakeConnectivity(devices=devices)
    service = RemoteAccessService(
        first, cache_path=cache,
        probe=lambda host, **kwargs: pytest.fail("no search"),
    )
    assert service.connect(endpoint="10.0.0.5:43095")["success"] is True
    assert json.loads(cache.read_text(encoding="utf-8"))["ports"] == {"10.0.0.5": 43095}

    second = FakeConnectivity(devices=devices)
    restarted = RemoteAccessService(
        second, cache_path=cache,
        probe=lambda host, **kwargs: pytest.fail("no search after a restart"),
    )
    result = restarted.connect(endpoint="10.0.0.5")
    assert result["success"] is True
    assert result["port"] == 43095
    assert ("connect", "10.0.0.5:43095") in second.calls


def test_one_port_is_kept_for_each_private_address(tmp_path):
    cache = tmp_path / "ports.json"
    save_port_cache(cache, {"10.0.0.5": 43095, "10.0.0.6": 5555})
    assert load_port_cache(cache) == {"10.0.0.5": 43095, "10.0.0.6": 5555}

    save_port_cache(cache, {"10.0.0.5": 40001, "10.0.0.6": 5555})
    assert load_port_cache(cache) == {"10.0.0.5": 40001, "10.0.0.6": 5555}


def test_a_broken_port_cache_file_is_ignored(tmp_path):
    cache = tmp_path / "ports.json"
    cache.write_text("{not json", encoding="utf-8")
    connectivity = FakeConnectivity(devices="List of devices attached\n10.0.0.5:5555\tdevice\n")
    service = RemoteAccessService(
        connectivity, cache_path=cache, probe=lambda host, **kwargs: [5555],
        handshake=lambda host, port: True,
    )
    assert service.connect(endpoint="10.0.0.5")["success"] is True
    assert load_port_cache(cache) == {"10.0.0.5": 5555}


def test_the_port_file_sits_next_to_the_database():
    connectivity = SimpleNamespace(db_path=str(Path("data") / "lab.sqlite3"))
    expected = Path("data") / "remote_ports.json"
    assert default_cache_path(connectivity) == expected
    assert default_cache_path(SimpleNamespace())

