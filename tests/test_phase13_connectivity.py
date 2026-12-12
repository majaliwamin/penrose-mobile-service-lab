from ui_utils import ui_source

"""Mocked coverage for multi-transport device connectivity.

No physical Android device, Wi-Fi network or Bluetooth adapter is required.
Every process invocation is intercepted by ``FakeRunner``.
"""

import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.api.server import build_server
from app.engines.android_diagnostics.commands import CommandResult, CommandRunner
from app.services.connectivity.bluetooth import assess_bluetooth
from app.services.connectivity.config import ConnectivityConfig, validate_setting
from app.services.connectivity.service import (
    ConnectivityBlocked,
    ConnectivityWorkspaceService,
)
from app.services.connectivity.toolchain import assess_toolchain
from app.services.connectivity.usb import USBTransport, parse_adb_devices_l
from app.services.connectivity.usb_diagnostics import assess_usb
from app.services.connectivity.validation import (
    ConnectivityValidationError,
    validate_endpoint,
    validate_executable_path,
    validate_pairing_code,
    validate_port,
)
from app.services.connectivity.wifi import WiFiADBTransport, parse_mdns_services
from app.services.connectivity.windows_usb import assess_windows_usb, parse_pnp_devices
from app.services.diagnostics.adapters import (
    ReadOnlyCommandError,
    SafeCommandRunner,
    validate_connectivity_action,
    validate_read_only,
)
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.rbac_service import RBACService

ROOT = Path(__file__).resolve().parents[1]
UI_INDEX = ROOT / "app" / "api" / "static" / "index.html"
PAIR_CODE = "123456"
ENDPOINT = "192.168.1.20:5555"

ADB_DEVICES = (
    "List of devices attached\n"
    "USB111\tdevice product:ck8 model:CK8 transport_id:1\n"
    "USB222\tunauthorized transport_id:2\n"
    f"{ENDPOINT}\tdevice product:wifi model:WIFI transport_id:3\n"
    "daemon started successfully *\n"
)
FASTBOOT_DEVICES = "FAST333\tfastboot\n< waiting for any device >\n"
MDNS_SERVICES = (
    "List of discovered mdns services:\n"
    "adb-tls-pairing._tcp.local. 192.168.1.30 7123\n"
    "adb-tls-connect._tcp.local. 192.168.1.31 5555\n"
)


class FakeRunner:
    """Explicit double that records commands and never launches a process."""

    def __init__(self, responses=None):
        self.responses = responses or {}
        self.calls = []
        self.stdin = []

    def locate(self, executable):
        return True

    def resolve(self, executable):
        return f"mock:{executable}", "mock", ""

    def run(self, executable, args, timeout=None, input_text=None):
        key = (str(executable), tuple(str(arg) for arg in args))
        self.calls.append(key)
        self.stdin.append((key, input_text))
        return self.responses.get(key, CommandResult(0, "", ""))


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "phase13.sqlite3"
    return path


def make_runner():
    return FakeRunner({
        ("adb", ("devices", "-l")): CommandResult(0, ADB_DEVICES, ""),
        ("fastboot", ("devices",)): CommandResult(0, FASTBOOT_DEVICES, ""),
        ("adb", ("connect", ENDPOINT)): CommandResult(
            0, f"connected to {ENDPOINT}", ""
        ),
        ("adb", ("disconnect", ENDPOINT)): CommandResult(
            0, f"disconnected {ENDPOINT}", ""
        ),
        ("adb", ("disconnect",)): CommandResult(0, "disconnected everything", ""),
        ("adb", ("tcpip", "5555")): CommandResult(
            0, "restarting adbd in TCP/IP mode on port 5555", ""
        ),
        ("adb", ("-s", "USB111", "tcpip", "5555")): CommandResult(
            0, "restarting adbd in TCP/IP mode on port 5555", ""
        ),
        ("adb", ("pair", ENDPOINT)): CommandResult(
            0, f"Successfully paired to {ENDPOINT} using code {PAIR_CODE}", ""
        ),
        ("adb", ("mdns", "services")): CommandResult(0, MDNS_SERVICES, ""),
        ("adb", ("version",)): CommandResult(
            0, "Android Debug Bridge version 1.0.41\nVersion 37.0.3", ""
        ),
        ("fastboot", ("--version",)): CommandResult(
            0, "fastboot version 37.0.3", ""
        ),
    })


def make_service(db_path, *, runner=None, config=None):
    runner = runner or make_runner()
    usb = USBTransport(SafeCommandRunner(runner))
    wifi = WiFiADBTransport(SafeCommandRunner(runner))
    return ConnectivityWorkspaceService(
        db_path, usb=usb, wifi=wifi,
        audit=AdminAuditService(db_path), rbac=RBACService(db_path),
        config=config,
    ), runner


ADMIN = {"actor": "tech-admin", "role": "administrator"}
TECH = {"actor": "tech", "role": "technician"}


# ------------------------------------------------------------------ validation
def test_endpoint_port_and_pairing_validation():
    assert validate_endpoint(" 192.168.1.20:5555 ") == ENDPOINT
    assert validate_endpoint("[2001:0db8::1]:5555") == "[2001:db8::1]:5555"
    assert validate_port("5555") == 5555
    assert validate_pairing_code("12 34 56") == PAIR_CODE
    for bad in ("host;5555", "bad host:5555", "host:70000", "[bad::host]:5555", "2001:db8::1:5555", "host"):
        with pytest.raises(ConnectivityValidationError):
            validate_endpoint(bad)
    with pytest.raises(ConnectivityValidationError):
        validate_port("22")
    with pytest.raises(ConnectivityValidationError):
        validate_pairing_code("abc123")


def test_command_runner_resolution_prefers_configured_paths(tmp_path, monkeypatch):
    adb = tmp_path / "adb-tool"
    adb.write_text("")
    monkeypatch.setenv("ADB_PATH", str(tmp_path / "missing-adb"))
    runner = CommandRunner(executable_paths={
        "adb": str(adb),
        "fastboot": str(tmp_path / "missing-fastboot"),
    })
    assert runner.resolve("adb") == (str(adb), "configured", "")
    assert runner.resolve("fastboot")[0] is None
    assert runner.resolve("fastboot")[1] == "configured"
    runner.set_executable_paths({})
    assert runner.resolve("adb") == (None, "environment", "ADB_PATH is not a file")


def test_connectivity_config_validates_tool_path_overrides(tmp_path):
    adb = tmp_path / "adb"
    adb.write_text("")
    config = ConnectivityConfig.load(environ={
        "PENROSE_CONNECT_ADB_PATH": str(adb),
    })
    assert config.adb_path == str(adb)
    assert config.tool_paths() == {"adb": str(adb), "fastboot": ""}
    assert validate_setting("fastboot_path", str(adb)) == str(adb)
    with pytest.raises(ConnectivityValidationError):
        validate_setting("adb_path", "tool\x00path")
    with pytest.raises(ConnectivityValidationError):
        validate_executable_path("x" * 1025)


def test_toolchain_reports_missing_configured_file(tmp_path, monkeypatch):
    monkeypatch.delenv("ADB_PATH", raising=False)
    runner = CommandRunner(executable_paths={"adb": str(tmp_path / "missing-adb")})
    tools = assess_toolchain(runner)
    adb = next(item for item in tools if item["name"] == "adb")
    assert adb["status"] == "unavailable"
    assert adb["source"] == "configured"
    assert "not a file" in adb["detail"]
    assert adb["version_status"] == "not_run"


def test_connectivity_command_allowlist_is_narrow():
    assert validate_connectivity_action(["connect", ENDPOINT]) == ("connect", ENDPOINT)
    assert validate_connectivity_action(["disconnect"]) == ("disconnect",)
    assert validate_connectivity_action(["tcpip", "5555"]) == ("tcpip", "5555")
    assert validate_connectivity_action(["-s", "USB111", "tcpip", "5555"]) == (
        "-s", "USB111", "tcpip", "5555"
    )
    assert validate_connectivity_action(["pair", ENDPOINT]) == ("pair", ENDPOINT)
    assert validate_connectivity_action(["mdns", "services"]) == ("mdns", "services")
    for args in (
        ["shell", "getprop"], ["reboot"], ["connect", "host;5555"],
        ["tcpip", "22"], ["connect", "host:5555", "extra"],
    ):
        with pytest.raises(ReadOnlyCommandError):
            validate_connectivity_action(args)
    with pytest.raises(ReadOnlyCommandError):
        validate_read_only("adb", ["connect", ENDPOINT])


def test_pairing_code_is_stdin_only_and_never_an_argument():
    runner = FakeRunner({("adb", ("pair", ENDPOINT)): CommandResult(0, "paired", "")})
    safe = SafeCommandRunner(runner)
    safe.run("adb", ["pair", ENDPOINT], input_text=PAIR_CODE)
    assert runner.calls == [("adb", ("pair", ENDPOINT))]
    assert runner.stdin[0][1] == PAIR_CODE
    assert PAIR_CODE not in " ".join(" ".join(call[1]) for call in runner.calls)
    with pytest.raises(ReadOnlyCommandError):
        safe.run("adb", ["connect", ENDPOINT], input_text=PAIR_CODE)


# ---------------------------------------------------------- Windows PnP USB
def test_windows_pnp_parser_keeps_phone_rows_and_masks_instance_ids():
    output = json.dumps([
        {
            "Class": "USB",
            "FriendlyName": "Samsung Android ADB Interface",
            "InstanceId": "USB\\\\VID_04E8&PID_6860\\\\SERIAL123456",
            "Status": "OK",
        },
        {
            "Class": "USB",
            "FriendlyName": "USB Root Hub",
            "InstanceId": "USB\\\\ROOT_HUB30",
            "Status": "OK",
        },
    ])
    devices = parse_pnp_devices(output)
    assert len(devices) == 1
    assert "Samsung" in devices[0]["name"]
    assert "SERIAL123456" not in json.dumps(devices)
    assert devices[0]["status"] == "ok"
    assert devices[0]["identification"]["vendor_id"] == "04E8"
    assert devices[0]["identification"]["product_id"] == "6860"
    assert devices[0]["identification"]["manufacturer"] == "Samsung"
    assert devices[0]["identification"]["usb_mode"] == "adb_interface"


def test_windows_pnp_diagnostics_uses_fixed_read_only_command(monkeypatch):
    from app.services.connectivity import windows_usb

    monkeypatch.setattr(windows_usb.shutil, "which", lambda name: "C:/Windows/powershell.exe")
    calls = []

    class Result:
        returncode = 0
        stdout = json.dumps({
            "Class": "AndroidUsbDevice",
            "FriendlyName": "Android Composite ADB Interface",
            "InstanceId": "USB\\\\VID_18D1&PID_4EE7\\\\PRIVATE123",
            "Status": "OK",
        })
        stderr = ""

    def fake_run(args, **kwargs):
        calls.append((args, kwargs))
        return Result()

    result = assess_windows_usb(platform_name="nt", runner=fake_run)
    assert result["status"] == "detected"
    assert result["count"] == 1
    assert "PRIVATE123" not in json.dumps(result)
    args, kwargs = calls[0]
    assert args[0] == "C:/Windows/powershell.exe"
    assert args[-1] == windows_usb._POWERSHELL_QUERY
    assert kwargs["shell"] is False
    assert kwargs["timeout"] <= 8


def test_windows_pnp_diagnostics_reports_unsupported_off_windows():
    result = assess_windows_usb(platform_name="posix")
    assert result["supported"] is False
    assert result["status"] == "unsupported"
    assert result["devices"] == []


# ------------------------------------------------------------------------- USB
def test_adb_l_parser_keeps_multiple_devices_and_properties():
    parsed = parse_adb_devices_l(ADB_DEVICES)
    assert [item["serial"] for item in parsed] == [
        "USB111", "USB222", ENDPOINT,
    ]
    assert parsed[0]["state"] == "authorized"
    assert parsed[0]["properties"]["model"] == "CK8"
    assert parsed[1]["state"] == "unauthorized"
    assert parsed[2]["properties"]["model"] == "WIFI"


def test_usb_discovery_deduplicates_by_transport_and_identifier(db_path):
    service, runner = make_service(db_path)
    snapshot = service.refresh(ADMIN)
    devices = snapshot["devices"]
    assert sorted((item["transport"], item["connection_state"]) for item in devices) == sorted([
        ("usb_adb", "authorized"), ("usb_adb", "unauthorized"),
        ("usb_fastboot", "connected"), ("wifi_adb", "authorized"),
    ])
    assert len(devices) == len({item["id"] for item in devices})
    network = [item for item in devices if item["transport"] == "wifi_adb"]
    assert network[0]["endpoint_masked"] == "[REDACTED]:5555"
    assert "Cable brand and model are not exposed by ADB" in json.dumps(snapshot)
    assert ("adb", ("devices", "-l")) in runner.calls
    assert ("fastboot", ("devices",)) in runner.calls


def test_refresh_marks_failed_discovery_stale_then_removes_disconnected_devices(db_path):
    service, runner = make_service(db_path)

    initial = service.refresh(ADMIN)
    assert len(initial["devices"]) == 4
    assert all(item["confidence"] != "low" for item in initial["devices"])

    # An ADB failure must not erase the last-known inventory.
    runner.responses[("adb", ("devices", "-l"))] = CommandResult(
        1, "", "ADB server unavailable"
    )
    failed = service.refresh(ADMIN)
    assert len(failed["devices"]) == 4
    assert all(item["confidence"] == "low" for item in failed["devices"])
    assert all(
        any("may be stale" in note for note in item["notes"])
        for item in failed["devices"]
    )

    # A later complete scan with no devices is authoritative and clears stale rows.
    runner.responses[("adb", ("devices", "-l"))] = CommandResult(
        0, "List of devices attached\n", ""
    )
    runner.responses[("fastboot", ("devices",))] = CommandResult(0, "", "")
    empty = service.refresh(ADMIN)
    assert empty["devices"] == []


def test_snapshot_reconciliation_is_scoped_to_selected_transport(db_path):
    service, _ = make_service(db_path)
    service.refresh(ADMIN)

    service._mark_snapshot_stale({"usb_adb"})
    usb_rows = [item for item in service.endpoints.values() if item.transport == "usb_adb"]
    assert usb_rows
    assert all(item.confidence == "low" for item in usb_rows)

    service._replace_snapshot({"usb_adb"}, [])
    remaining = {item.transport for item in service.endpoints.values()}
    assert "usb_adb" not in remaining
    assert "usb_fastboot" in remaining
    assert "wifi_adb" in remaining


# ------------------------------------------------------------------- Wi-Fi/BLE
def test_mdns_connect_advertisement_is_correlated_with_live_adb_state(db_path):
    service, runner = make_service(db_path)
    # The mDNS connect service and ADB device list advertise the same endpoint.
    runner.responses[("adb", ("devices", "-l"))] = CommandResult(
        0,
        "List of devices attached\n"
        "192.168.1.31:5555\tdevice product:wifi model:PHONE transport_id:9\n",
        "",
    )
    service.refresh(ADMIN)
    mdns = service.mdns(TECH)
    connect_row = next(
        item for item in mdns["endpoints"]
        if item["properties"]["service"] == "_adb-tls-connect"
    )
    assert connect_row["connection_state"] == "authorized"
    assert connect_row["capabilities"]["adb_shell"] is True
    assert next(
        item for item in mdns["correlation"]
        if item["service"] == "_adb-tls-connect"
    )["correlation"] == "adb_connected"


def test_wifi_actions_and_mdns_are_explicit_and_redacted(db_path):
    service, runner = make_service(db_path)
    assert service.connect(TECH, endpoint=ENDPOINT)["success"] is True
    assert service.tcpip(TECH, port=5555, serial="USB111")["success"] is True
    assert service.disconnect(TECH, endpoint=ENDPOINT)["success"] is True

    mdns = service.mdns(TECH)
    assert mdns["status"] == "ok"
    assert mdns["count"] == 2
    assert {item["connection_state"] for item in mdns["endpoints"]} == {
        "pairing_required", "discovered",
    }
    assert {item["correlation"] for item in mdns["correlation"]} == {
        "pairing_available", "discovered_not_connected",
    }
    assert ("adb", ("mdns", "services")) in runner.calls

    paired = service.pair(TECH, endpoint=ENDPOINT, pairing_code=PAIR_CODE)
    assert paired["success"] is True
    assert paired["pairing_code"] == "[REDACTED]"
    assert PAIR_CODE not in paired["detail"]
    assert PAIR_CODE not in json.dumps(service.snapshot(ADMIN, include_target=True))
    assert PAIR_CODE not in json.dumps(service.audit_events(ADMIN))
    assert service.audit.verify_chain()["status"] == "verified"


def test_bluetooth_reports_unsupported_not_simulated():
    assessment = assess_bluetooth()
    assert assessment["supported"] is False
    assert assessment["status"] == "unsupported"
    assert assessment["capabilities"] == {
        "adb_shell": False, "fastboot": False, "diagnostics": False,
        "connect": False, "pair": False,
    }


def test_mdns_parser_skips_malformed_rows():
    output = (
        "List of discovered mdns services:\n"
        "adb-tls-connect._tcp.local. 192.168.1.31 5555\n"
        "nonsense line\n"
        "adb-tls-pairing._tcp.local. bad_host 7123\n"
    )
    assert len(parse_mdns_services(output)) == 1


def test_mdns_parser_handles_host_port_ipv6_and_deduplicates():
    output = (
        "List of discovered mdns services:\n"
        "adb-tls-connect._tcp.local. 192.168.1.40 5555\n"
        "adb-tls-connect._tcp.local. 192.168.1.40:5555\n"
        "adb-tls-pairing._tcp.local. [2001:db8::2]:7123\n"
        "adb-other._tcp.local. 192.168.1.41 9999\n"
    )
    endpoints = parse_mdns_services(output)
    assert len(endpoints) == 2
    assert {item.endpoint for item in endpoints} == {
        "192.168.1.40:5555", "[2001:db8::2]:7123",
    }
    pairing = next(item for item in endpoints if item.connection_state == "pairing_required")
    assert pairing.capabilities["pair"] is True
    assert pairing.capabilities["connect"] is False
    assert all(item.capabilities["adb_shell"] is False for item in endpoints)
    assert all("reachability is not confirmed" in item.notes[0] for item in endpoints)


# --------------------------------------------------------------- RBAC and audit
def test_settings_requires_admin_and_blocked_event_is_appended(db_path):
    service, _ = make_service(db_path)
    with pytest.raises(PermissionError):
        service.settings(TECH, values={"tcpip_port": 6000})
    blocked = service.audit_events(ADMIN)
    assert any(
        event["action"] == "connectivity.settings" and event["outcome"] == "blocked"
        for event in blocked
    )
    assert service.settings(ADMIN, values={"tcpip_port": 6000})["tcpip_port"] == 6000
    with pytest.raises(ConnectivityValidationError):
        service.settings(ADMIN, values={"pairing_code": PAIR_CODE})
    assert service.audit.verify_chain()["status"] == "verified"


def test_rate_limit_appends_blocked_event(db_path):
    config = ConnectivityConfig(max_attempts_per_minute=1)
    service, _ = make_service(db_path, config=config)
    service.refresh(ADMIN)
    with pytest.raises(ConnectivityBlocked):
        service.refresh(ADMIN)
    events = service.audit_events(ADMIN)
    assert any(
        event["action"] == "connectivity.discovery"
        and event["outcome"] == "blocked"
        and "rate_limit" in json.dumps(event["details"])
        for event in events
    )


def test_toolchain_diagnostics_are_read_only_and_audited(db_path):
    service, runner = make_service(db_path)
    tools = service.toolchain(ADMIN)
    assert [item["name"] for item in tools] == ["adb", "fastboot"]
    assert all(item["status"] == "available" for item in tools)
    assert tools[0]["source"] == "mock"
    assert "1.0.41" in tools[0]["version"]
    assert ("adb", ("version",)) in runner.calls
    assert ("fastboot", ("--version",)) in runner.calls


def test_usb_diagnostics_explains_no_device_without_modifying_anything():
    runner = FakeRunner({
        ("adb", ("devices", "-l")): CommandResult(0, "List of devices attached\n", ""),
        ("fastboot", ("devices",)): CommandResult(0, "", ""),
    })
    result = assess_usb(runner, timeout=1)
    assert result["adb"]["summary"] == "no_devices"
    assert result["fastboot"]["summary"] == "no_devices"
    assert result["adb"]["count"] == 0
    assert any("data-capable cable" in item for item in result["guidance"])
    assert any("same machine" in item for item in result["guidance"])
    assert ("adb", ("devices", "-l")) in runner.calls
    assert ("fastboot", ("devices",)) in runner.calls
    assert result["safety"]["device_modification"] == "disabled"


def test_usb_diagnostics_masks_serials_and_reports_unauthorized_state():
    runner = FakeRunner({
        ("adb", ("devices", "-l")): CommandResult(
            0, "List of devices attached\nSERIAL123\tunauthorized transport_id:1\n", ""
        ),
        ("fastboot", ("devices",)): CommandResult(0, "", ""),
    })
    result = assess_usb(runner, timeout=1)
    assert result["adb"]["summary"] == "unauthorized"
    assert result["adb"]["devices"][0]["state"] == "unauthorized"
    assert any("Allow USB debugging" in item for item in result["guidance"])
    assert "SERIAL123" not in json.dumps(result)


def test_tool_path_settings_publish_to_registered_runners(db_path, tmp_path):
    class Target:
        def __init__(self):
            self.paths = None

        def set_executable_paths(self, paths):
            self.paths = dict(paths)

    target = Target()
    service, _ = make_service(db_path)
    service.register_tool_path_target(target)
    adb = tmp_path / "adb"
    adb.write_text("")

    updated = service.settings(ADMIN, values={"adb_path": str(adb)})
    assert updated["adb_path"] == str(adb)
    assert target.paths["adb"] == str(adb)
    assert "adb_path" in json.dumps(service.audit_events(ADMIN))
    assert service.audit.verify_chain()["status"] == "verified"


# ------------------------------------------------------------------------- API
def request(base, path, payload=None, query=""):
    headers = {"Content-Type": "application/json"}
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path + query,
        data=data,
        method="POST" if data is not None else "GET",
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def api(db_path):
    service, _ = make_service(db_path)
    server = build_server("127.0.0.1", 0, db_path, connectivity=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_api_reports_real_state_and_masks_secrets(api):
    status, snapshot = request(api, "/api/connectivity")
    assert status == 200
    assert snapshot["service"] == "connectivity"
    assert [item["transport"] for item in snapshot["transports"]] == [
        "usb", "wifi_adb", "bluetooth",
    ]
    assert [item["name"] for item in snapshot["toolchain"]] == ["adb", "fastboot"]
    assert snapshot["settings"]["adb_path"] == ""
    assert all("target" not in item for item in snapshot["devices"])

    status, tools = request(api, "/api/connectivity/toolchain")
    assert status == 200
    assert [item["name"] for item in tools["tools"]] == ["adb", "fastboot"]

    status, usb = request(api, "/api/connectivity/usb")
    assert status == 200
    assert usb["adb"]["summary"] == "mixed"
    assert usb["adb"]["count"] >= 3
    assert usb["fastboot"]["summary"] == "ready"
    assert any("same machine" in item for item in usb["guidance"])
    assert "USB111" not in json.dumps(usb)
    assert "USB222" not in json.dumps(usb)
    assert "FAST333" not in json.dumps(usb)

    status, refreshed = request(api, "/api/connectivity/refresh", {}, query="?role=administrator&actor=tech-admin")
    assert status == 200
    assert len(refreshed["devices"]) >= 4

    status, paired = request(api, "/api/connectivity/pair", {
        "endpoint": ENDPOINT, "pairing_code": PAIR_CODE,
    }, query="?role=administrator&actor=tech-admin")
    assert status == 200
    assert paired["pairing_code"] == "[REDACTED]"
    assert PAIR_CODE not in json.dumps(paired)

    status, blocked = request(api, "/api/connectivity/settings", {
        "values": {"tcpip_port": 6000},
    }, query="?role=technician&actor=tech")
    assert status == 403
    assert "settings.write" in blocked["error"]

    status, events = request(api, "/api/connectivity/audit", query="?role=administrator")
    assert status == 200
    assert any(event["outcome"] == "blocked" for event in events["events"])
    assert PAIR_CODE not in json.dumps(events)


# --------------------------------------------------------------------------- UI
def test_connectivity_ui_is_integrated_and_has_no_screenshot_values():
    html = ui_source()
    for marker in (
        'data-goto="connectivity"', 'id="connectivity"', 'id="conn-transports"',
        'id="conn-devices"', 'id="conn-details"', 'id="conn-pairing-code"',
        'id="conn-audit"', 'id="dash-connectivity-panel"',
        'id="conn-toolchain"', 'id="conn-usb"', 'id="conn-usb-check"',
        'id="conn-setting-adb-path"', 'id="conn-setting-fastboot-path"',
        'data-dash-permission="diagnostics.run"', 'data-dash-permission="settings.write"',
        "No cable whitelist", "Bluetooth support: not available yet",
        "Toolchain diagnostics", "USB detection check", "Check USB detection",
        "configured path is not a file", "/api/connectivity/usb",
        "/api/connectivity", "X-Session-Token",
    ):
        assert marker in html
    assert "<iframe" not in html.lower()
    # Match rendered text nodes so CSS colours and SVG viewBox dimensions are ignored.
    assert re.search(r">\s*(?:248|220)\s*<", html) is None
    for fabricated in ("88.7%", "32.3%", "14:32", "SM-A14 (A145F)"):
        assert fabricated not in html


def test_reconnection_refresh_preserves_first_seen_and_clears_stale_warning(db_path):
    service, runner = make_service(db_path)
    service.refresh(ADMIN)
    original = next(
        item for item in service.endpoints.values()
        if item.transport == "usb_adb" and item.serial == "USB111"
    )
    original.first_seen = "2026-01-01T00:00:00+00:00"
    original.last_seen = "2026-01-02T00:00:00+00:00"

    # A partial scan failure retains the last-known row and marks it stale.
    runner.responses[("adb", ("devices", "-l"))] = CommandResult(
        1, "", "temporary ADB server interruption"
    )
    service.refresh(ADMIN)
    stale = next(
        item for item in service.endpoints.values()
        if item.transport == "usb_adb" and item.serial == "USB111"
    )
    assert stale.first_seen == "2026-01-01T00:00:00+00:00"
    assert stale.last_seen == "2026-01-02T00:00:00+00:00"
    assert stale.confidence == "low"
    assert any("may be stale" in note for note in stale.notes)

    # A later successful scan confirms reappearance without resetting history.
    runner.responses[("adb", ("devices", "-l"))] = CommandResult(0, ADB_DEVICES, "")
    service.refresh(ADMIN)
    reconnected = next(
        item for item in service.endpoints.values()
        if item.transport == "usb_adb" and item.serial == "USB111"
    )
    assert reconnected.first_seen == "2026-01-01T00:00:00+00:00"
    assert reconnected.last_seen != "2026-01-02T00:00:00+00:00"
    assert reconnected.confidence == "high"
    assert not any("may be stale" in note for note in reconnected.notes)


def test_same_device_identifier_keeps_separate_transport_evidence(db_path):
    service, _ = make_service(db_path)
    from app.services.connectivity.models import DeviceEndpoint

    usb = DeviceEndpoint(
        serial="SHARED-SERIAL", transport="usb_adb", connection_state="authorized",
        endpoint="SHARED-SERIAL", discovery_source="adb devices -l",
    )
    wifi = DeviceEndpoint(
        serial="SHARED-SERIAL", transport="wifi_adb", connection_state="authorized",
        endpoint="SHARED-SERIAL", discovery_source="adb devices -l",
    )
    service._merge([usb, wifi])
    matches = [
        item for item in service.endpoints.values()
        if item.serial == "SHARED-SERIAL"
    ]
    assert {item.transport for item in matches} == {"usb_adb", "wifi_adb"}
    assert len({item.device_id for item in matches}) == 1


def test_handover_diagnostics_reports_low_confidence_candidate_without_merging(db_path):
    service, _ = make_service(db_path)
    from app.services.connectivity.models import DeviceEndpoint

    usb = DeviceEndpoint(
        serial="PRIVATE-USB-SERIAL", transport="usb_adb",
        connection_state="authorized", endpoint="PRIVATE-USB-SERIAL",
        discovery_source="adb devices -l",
        properties={"manufacturer": "Example", "model": "MNH-Phone", "device": "mnh"},
    )
    wifi = DeviceEndpoint(
        serial="192.168.1.90:5555", transport="wifi_adb",
        connection_state="authorized", endpoint="192.168.1.90:5555",
        discovery_source="adb devices -l",
        properties={"manufacturer": "Example", "model": "MNH-Phone", "device": "mnh"},
    )
    service._merge([usb, wifi])

    result = service._handover_diagnostics()
    assert result["candidate_count"] == 1
    candidate = result["candidates"][0]
    assert candidate["assessment"] == "possible_same_device"
    assert candidate["confidence"] == "low"
    assert candidate["automatic_merge"] is False
    assert set(candidate["shared_metadata"]) == {"manufacturer", "model", "device"}
    assert "PRIVATE-USB-SERIAL" not in json.dumps(result)
    # Cross-transport evidence remains two separate observations.
    assert len([
        item for item in service.endpoints.values()
        if item.serial in {"PRIVATE-USB-SERIAL", "192.168.1.90:5555"}
    ]) == 2


def test_handover_diagnostics_does_not_match_on_model_alone_when_values_differ(db_path):
    service, _ = make_service(db_path)
    from app.services.connectivity.models import DeviceEndpoint

    usb = DeviceEndpoint(
        serial="USB-ONE", transport="usb_adb", connection_state="authorized",
        endpoint="USB-ONE", discovery_source="adb devices -l",
        properties={"model": "Model-A"},
    )
    wifi = DeviceEndpoint(
        serial="192.168.1.91:5555", transport="wifi_adb",
        connection_state="authorized", endpoint="192.168.1.91:5555",
        discovery_source="adb devices -l",
        properties={"model": "Model-B"},
    )
    service._merge([usb, wifi])
    assert service._handover_diagnostics()["candidate_count"] == 0
