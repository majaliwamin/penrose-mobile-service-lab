"""End-to-end QR enrollment flow between the workstation and a LAN agent.

These tests use real loopback TCP sockets and the real ``MirrorStream``
handshake. They model the Android agent by sending the protocol hello frame;
they do not model H.264 pixels or MediaProjection consent.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import socket
import ssl
import threading
import time
import urllib.error
import urllib.request
from urllib.parse import parse_qs, urlsplit

import pytest

from app.api.server import build_server
from app.services.remote_workstation.config import RemoteWorkstationConfig
from app.services.remote_workstation.enrollment import EnrollmentError
from app.services.remote_workstation.evidence import EvidenceStore
from app.services.remote_workstation.lan import LanStreamListener, lan_addresses
from app.services.remote_workstation.protocol import (
    PROTOCOL,
    TYPE_HELLO,
    encode_json,
    parse_hello,
    token_digest,
)
from app.services.remote_workstation.session import (
    RemoteWorkstationService,
    SessionNotFound,
)

IDENTITY = {"actor": "tech-1", "role": "technician"}


class StubADB:
    """ADB is not used by the QR LAN path; fail loudly if the host calls it."""

    def resolve(self):
        return "adb"

    def __getattr__(self, name):
        raise AssertionError(f"QR LAN flow must not call ADB.{name}")


def make_service(tmp_path, **overrides):
    values = {
        "enabled": True,
        "evidence_root": tmp_path / "evidence",
        "max_sessions": 2,
        "input_per_second": 5,
    }
    values.update(overrides)
    config = RemoteWorkstationConfig(**values)
    return RemoteWorkstationService(
        tmp_path / "qr.sqlite3",
        config=config,
        adb=StubADB(),
        evidence=EvidenceStore(config.evidence_dir),
    )


def hello_message(token, session_id, **extra):
    message = {
        "protocol": PROTOCOL,
        "codec": "h264",
        "width": 540,
        "height": 1200,
        "panel_width": 1080,
        "panel_height": 2408,
        "rotation": 0,
        "density": 450,
        "agent_version": "penrose-agent/1.0",
        "token_digest": token_digest(token),
        "session_id": session_id,
        "model": "SM-M135FU",
        "manufacturer": "samsung",
        "android": "14",
        "brand": "samsung",
        "device": "m13",
        "product": "m13nsds",
        "board": "exynos850",
        "hardware": "exynos850",
        "build_id": "UP1A.231005.007",
        "fingerprint": "samsung/m13nsds/m13:14/UP1A.231005.007:user/release-keys",
        "abis": ["armeabi-v7a", "armeabi"],
        "sdk": 34,
        "soc_manufacturer": "samsung",
        "soc_model": "Exynos 850",
        "battery": {
            "level": 67,
            "status": "charging",
            "plugged": "usb",
            "charging": True,
            "external_power": True,
            "temperature_c": 29.5,
            "voltage_mv": 4100,
            "health": "good",
        },
        "storage": {
            "total_bytes": 64_000_000_000,
            "available_bytes": 20_000_000_000,
        },
        "memory": {
            "total_bytes": 4_000_000_000,
            "available_bytes": 1_500_000_000,
            "low_memory": False,
        },
        "thermal": {"status": "light"},
        "network": {"transport": "wifi", "connected": True},
        "cameras": {"count": 4},
        "sensors": {"count": 23},
    }
    message.update(extra)
    return message


def tls_client_socket(port, *, pin=None, timeout=4.0):
    """Connect like the Android agent: TLS plus a SHA-256 certificate pin."""
    raw = socket.create_connection(("127.0.0.1", port), timeout=timeout)
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    try:
        sock = context.wrap_socket(raw, server_hostname="penrose-workstation")
    except (ssl.SSLError, OSError):
        raw.close()
        raise
    if pin is not None:
        der = sock.getpeercert(binary_form=True)
        actual = hashlib.sha256(der).hexdigest() if der else ""
        if actual != pin:
            sock.close()
            raise AssertionError("LAN certificate does not match the QR pin")
    return sock


def connect_agent(port, hello, *, pin, timeout=4.0):
    sock = tls_client_socket(port, pin=pin, timeout=timeout)
    sock.sendall(encode_json(TYPE_HELLO, hello))
    return sock


def assert_closed(sock):
    sock.settimeout(3)
    try:
        assert sock.recv(16) == b""
    except (ssl.SSLError, OSError):
        pass


def wait_for(predicate, timeout=4.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(0.02)
    return predicate()


def wait_for_streaming(service, session_id, timeout=6.0):
    deadline = time.monotonic() + timeout
    last = {}
    while time.monotonic() < deadline:
        last = service.refresh(IDENTITY, session_id)
        if last.get("state") == "streaming":
            return last
        time.sleep(0.02)
    raise AssertionError(
        "session did not reach streaming: state="
        f"{last.get('state')!r} reason={last.get('state_reason')!r}"
    )


def enroll(service, session_id, token, *, endpoint="http://192.168.1.50:8765"):
    rendezvous = service.prepare_lan_enrollment(
        IDENTITY, session_id, advertised_host="192.168.1.50"
    )
    enrollment = service.enrollment.create(
        session_id=session_id,
        actor=IDENTITY["actor"],
        endpoint=endpoint,
        session_token=token,
        stream_host="192.168.1.50",
        stream_port=rendezvous["port"],
        tls_fingerprint=rendezvous["tls_fingerprint"],
    )
    redeemed = service.enrollment.redeem(
        attempt_id=enrollment["payload"]["attempt_id"],
        token=enrollment["payload"]["token"],
        session_id=session_id,
    )
    return rendezvous, enrollment, redeemed


def test_qr_connection_is_confirmed_only_after_authenticated_handshake(tmp_path):
    service = make_service(tmp_path)
    created = service.create_qr_session(IDENTITY, consent=True)
    session_id = created["session_id"]
    token = created["session_token"]
    assert created["state"] == "awaiting_device"

    rendezvous, enrollment, redeemed = enroll(service, session_id, token)
    attempt_id = enrollment["payload"]["attempt_id"]
    assert redeemed["session_token"] == token
    assert service.enrollment.status(attempt_id, session_id=session_id)["state"] == "redeemed"
    # Redemption alone must not mark the device connected.
    assert service.refresh(IDENTITY, session_id)["state"] == "awaiting_device"

    # A stray client with the wrong token is rejected; the listener stays open.
    stray = connect_agent(
        rendezvous["port"], hello_message("not-the-session-token", session_id),
        pin=rendezvous["tls_fingerprint"],
    )
    assert_closed(stray)
    stray.close()
    stored = service._sessions[session_id]
    assert stored.lan_listener.alive is True
    assert service.refresh(IDENTITY, session_id)["state"] == "awaiting_device"

    # The real agent completes the handshake with the session token digest.
    agent = connect_agent(
        rendezvous["port"], hello_message(token, session_id),
        pin=rendezvous["tls_fingerprint"],
    )
    try:
        session = wait_for_streaming(service, session_id)
        assert session["state"] == "streaming"
        assert service.enrollment.status(attempt_id, session_id=session_id)["state"] == "connected"
        device = session["device"]
        assert device["manufacturer"] == "samsung"
        assert device["model"] == "SM-M135FU"
        assert device["product"] == "m13nsds"
        assert device["platform_board"] == "exynos850"
        assert device["build_id"] == "UP1A.231005.007"
        assert device["transport"] == "lan_qr"
        assert device["device_ref"] == "qr-" + session_id
        assert device["soc_model"] == "Exynos 850"
        assert device["abis"] == ["armeabi-v7a", "armeabi"]
        assert device["sdk"] == 34
        assert device["battery"]["level"] == 67
        assert device["battery"]["charging"] is True
        assert device["battery"]["temperature_c"] == 29.5
        assert device["battery"]["voltage_mv"] == 4100
        profile = device["profile"]
        assert profile["storage"]["available_bytes"] == 20_000_000_000
        assert profile["memory"]["total_bytes"] == 4_000_000_000
        assert profile["thermal"]["status"] == "light"
        assert profile["network"]["transport"] == "wifi"
        assert profile["cameras"]["count"] == 4
        assert profile["sensors"]["count"] == 23
        assert wait_for(lambda: not stored.lan_listener.alive)
    finally:
        agent.close()

    # Stopping the session invalidates any unused QR attempt and closes the stream.
    stopped = service.stop(IDENTITY, session_id)
    assert stopped["state"] == "stopped"


def test_qr_lan_stream_uses_tls_pin_and_keeps_token_checks(tmp_path):
    service = make_service(tmp_path)
    created = service.create_qr_session(IDENTITY, consent=True)
    session_id = created["session_id"]
    token = created["session_token"]
    rendezvous, enrollment, redeemed = enroll(service, session_id, token)
    pin = rendezvous["tls_fingerprint"]
    assert len(pin) == 64 and all(ch in "0123456789abcdef" for ch in pin)
    assert enrollment["payload"]["tls_fingerprint"] == pin
    assert "tls_fingerprint=" + pin in enrollment["deep_link"]
    assert redeemed["tls_fingerprint"] == pin
    stored = service._sessions[session_id]

    # A cleartext client cannot talk to the TLS listener; the listener keeps waiting.
    plain = socket.create_connection(("127.0.0.1", rendezvous["port"]), timeout=3)
    plain.sendall(encode_json(TYPE_HELLO, hello_message(token, session_id)))
    assert_closed(plain)
    plain.close()
    assert service.refresh(IDENTITY, session_id)["state"] == "awaiting_device"
    assert stored.lan_listener.alive is True

    # The listener presents the certificate whose fingerprint is in the QR code.
    probe = tls_client_socket(rendezvous["port"], pin=pin)
    der = probe.getpeercert(binary_form=True)
    assert hashlib.sha256(der).hexdigest() == pin
    probe.close()
    assert wait_for(lambda: stored.lan_listener.alive is True)

    # A client that pins a different certificate refuses the connection.
    with pytest.raises(AssertionError):
        tls_client_socket(rendezvous["port"], pin="00" * 32)

    # Inside TLS the hello token digest and session id are still checked.
    stray = connect_agent(
        rendezvous["port"], hello_message("wrong-token", session_id), pin=pin
    )
    assert_closed(stray)
    stray.close()
    assert service.refresh(IDENTITY, session_id)["state"] == "awaiting_device"
    assert stored.lan_listener.alive is True

    agent = connect_agent(rendezvous["port"], hello_message(token, session_id), pin=pin)
    try:
        wait_for_streaming(service, session_id)
    finally:
        agent.close()
    service.stop(IDENTITY, session_id)


def test_qr_session_reconnects_with_a_new_qr_after_stream_drop(tmp_path):
    service = make_service(tmp_path)
    created = service.create_qr_session(IDENTITY, consent=True)
    session_id = created["session_id"]
    token = created["session_token"]
    rendezvous, _enrollment, _redeemed = enroll(service, session_id, token)
    agent = connect_agent(
        rendezvous["port"], hello_message(token, session_id),
        pin=rendezvous["tls_fingerprint"],
    )
    wait_for_streaming(service, session_id)

    agent.close()
    assert wait_for(
        lambda: service.refresh(IDENTITY, session_id)["state"] == "interrupted"
    )
    interrupted = service.refresh(IDENTITY, session_id)
    assert interrupted["state"] == "interrupted"
    assert interrupted["reconnects"] == 0

    # A dropped QR session must not try ADB attach; a fresh QR re-enrolls it.
    second, _enrollment2, _redeemed2 = enroll(service, session_id, token)
    session = service._sessions[session_id]
    assert session.state == "awaiting_device"
    assert session.lan_listener is not None and session.lan_listener.alive

    agent2 = connect_agent(
        second["port"], hello_message(token, session_id),
        pin=second["tls_fingerprint"],
    )
    try:
        wait_for_streaming(service, session_id)
        reconnected = service.refresh(IDENTITY, session_id)
        assert reconnected["state"] == "streaming"
        assert reconnected["reconnects"] == 1
        assert reconnected["device"]["model"] == "SM-M135FU"
    finally:
        agent2.close()
    service.stop(IDENTITY, session_id)


def test_cancel_and_stop_close_the_lan_listener_and_invalidate_tokens(tmp_path):
    service = make_service(tmp_path)
    created = service.create_qr_session(IDENTITY, consent=True)
    session_id = created["session_id"]
    token = created["session_token"]
    rendezvous = service.prepare_lan_enrollment(
        IDENTITY, session_id, advertised_host="192.168.1.50"
    )
    enrollment = service.enrollment.create(
        session_id=session_id,
        actor=IDENTITY["actor"],
        endpoint="http://192.168.1.50:8765",
        session_token=token,
        stream_host="192.168.1.50",
        stream_port=rendezvous["port"],
        tls_fingerprint=rendezvous["tls_fingerprint"],
    )
    attempt_id = enrollment["payload"]["attempt_id"]
    session = service._sessions[session_id]
    cancelled = service.cancel_qr_enrollment(IDENTITY, session_id, attempt_id)
    assert cancelled["state"] == "cancelled"
    assert session.state == "interrupted"
    assert wait_for(lambda: not session.lan_listener.alive if session.lan_listener else True)
    assert service.enrollment.status(attempt_id, session_id=session_id)["state"] == "cancelled"
    with pytest.raises(EnrollmentError):
        service.enrollment.redeem(
            attempt_id=attempt_id,
            token=enrollment["payload"]["token"],
            session_id=session_id,
        )

    # A second attempt can be generated; stopping the session cancels it.
    _rendezvous2, enrollment2, _redeemed = enroll(service, session_id, token)
    service.stop(IDENTITY, session_id)
    assert service.enrollment.status(
        enrollment2["payload"]["attempt_id"], session_id=session_id
    )["state"] == "cancelled"
    with pytest.raises(EnrollmentError):
        service.enrollment.redeem(
            attempt_id=enrollment2["payload"]["attempt_id"],
            token=enrollment2["payload"]["token"],
            session_id=session_id,
        )
    with pytest.raises(SessionNotFound):
        service.prepare_lan_enrollment(IDENTITY, session_id)


def test_lan_listener_expires_without_a_valid_handshake():
    seen = []
    listener = LanStreamListener(
        lambda sock: seen.append(sock) or False,
        host="127.0.0.1",
        port=0,
        deadline=0.3,
    )
    try:
        assert wait_for(lambda: not listener.alive, timeout=3.0)
        with pytest.raises(OSError):
            socket.create_connection(("127.0.0.1", listener.port), timeout=0.5).close()
    finally:
        listener.close()
        for item in seen:
            item.close()


def test_lan_addresses_never_include_loopback():
    addresses = lan_addresses()
    assert isinstance(addresses, list)
    for address in addresses:
        parsed = ipaddress.ip_address(address)
        assert not parsed.is_loopback
        assert not parsed.is_link_local


def test_hello_profile_is_optional_bounded_and_never_invented():
    minimal = parse_hello(json.dumps({
        "protocol": PROTOCOL,
        "codec": "h264",
        "width": 540,
        "height": 1200,
        "token_digest": "abc",
        "session_id": "rs-x",
    }).encode())
    assert minimal["profile"]["battery"]["level"] is None
    assert minimal["profile"]["storage"]["total_bytes"] is None
    assert minimal["profile"]["sdk"] is None
    assert minimal["profile"]["abis"] == []

    full = parse_hello(json.dumps(hello_message("secret", "rs-x")).encode())
    assert full["profile"]["sdk"] == 34
    assert full["profile"]["soc_model"] == "Exynos 850"
    assert full["profile"]["storage"]["available_bytes"] == 20_000_000_000
    assert full["profile"]["battery"]["temperature_c"] == 29.5

    bad = parse_hello(json.dumps(hello_message(
        "secret",
        "rs-x",
        sdk="not-a-number",
        abis="armeabi-v7a",
        battery={"level": 250, "temperature_c": 999, "charging": "yes", "voltage_mv": -4},
        storage={"total_bytes": -5, "available_bytes": "lots"},
        memory={"total_bytes": 10**20},
        cameras={"count": 999},
        sensors={"count": "many"},
        thermal={"status": ["hot"]},
        network={"transport": {"x": 1}, "connected": "yes"},
    )).encode())
    profile = bad["profile"]
    assert profile["sdk"] is None
    assert profile["abis"] == []
    assert profile["battery"]["level"] is None
    assert profile["battery"]["temperature_c"] is None
    assert profile["battery"]["charging"] is None
    assert profile["battery"]["voltage_mv"] is None
    assert profile["storage"]["total_bytes"] is None
    assert profile["storage"]["available_bytes"] is None
    assert profile["memory"]["total_bytes"] is None
    assert profile["cameras"]["count"] is None
    assert profile["sensors"]["count"] is None
    assert profile["thermal"]["status"] == ""
    assert profile["network"]["transport"] == ""
    assert profile["network"]["connected"] is None


def test_workstation_ui_offers_qr_enrollment_and_hides_adb_only_controls():
    from pathlib import Path

    html = (
        Path(__file__).parents[1] / "app" / "api" / "static" / "remote_workstation.html"
    ).read_text(encoding="utf-8")
    assert "Connect with Agent QR" in html
    assert "Browser QR (no app)" in html
    assert "Browser Connect — no app installation" in html
    assert "qrEnrollment" in html and "qrImage" in html
    assert "qrRegenerateBtn" in html and "qrCancelBtn" in html
    assert "qrLanHint" in html
    assert "hardwareIntelLink" in html and "remote_session_id=" in html
    assert 'id="qrConnectBtn"' in html
    assert '"interrupted"' in html
    assert "ADB-based remote input and evidence capture are not yet available in QR-only mode." in html
    assert "QR redemption alone does not mean the device is connected." in html
    assert "The phone stream uses TLS with a certificate pinned in this QR code." in html
    assert "unauthenticated" not in html.lower()


def test_android_agent_deep_link_permissions_and_profile_collection():
    from pathlib import Path

    root = Path(__file__).parents[1] / "android" / "penrose-agent"
    manifest = (root / "AndroidManifest.xml").read_text(encoding="utf-8")
    assert 'android:scheme="penrose"' in manifest
    assert 'android:host="enroll"' in manifest
    for permission in (
        "INTERNET",
        "ACCESS_NETWORK_STATE",
        "ACCESS_FINE_LOCATION",
        "ACCESS_COARSE_LOCATION",
        "FOREGROUND_SERVICE",
        "FOREGROUND_SERVICE_MEDIA_PROJECTION",
    ):
        assert f"android.permission.{permission}" in manifest
    # Location permissions are required only for the explicitly enabled
    # Find My Phone feature; sensitive telephony/SMS/accessibility access
    # remains absent from the agent.
    for forbidden in (
        "READ_PHONE_STATE",
        "READ_SMS",
        "BIND_ACCESSIBILITY_SERVICE",
    ):
        assert forbidden not in manifest
    profile = (
        root / "src" / "lab" / "penrose" / "remoteagent" / "DeviceProfile.java"
    ).read_text(encoding="utf-8")
    assert "registerReceiver" in profile
    assert "BATTERY_PROPERTY_CAPACITY" in profile
    assert "getCameraIdList" in profile
    assert "getSensorList" in profile
    assert "getCurrentThermalStatus" in profile
    server = (
        root / "src" / "lab" / "penrose" / "remoteagent" / "AgentServer.java"
    ).read_text(encoding="utf-8")
    assert "DeviceProfile.addTo(hello, context);" in server
    assert "TlsPin.connect(lanHost, lanPort, tlsFingerprint, 10000);" in server
    tls = (
        root / "src" / "lab" / "penrose" / "remoteagent" / "TlsPin.java"
    ).read_text(encoding="utf-8")
    assert "X509TrustManager" in tls
    assert "MessageDigest.getInstance(\"SHA-256\")" in tls
    assert "startHandshake" in tls
    assert "does not match the QR code" in tls
    activity = (
        root / "src" / "lab" / "penrose" / "remoteagent" / "MainActivity.java"
    ).read_text(encoding="utf-8")
    assert 'getQueryParameter("tls_fingerprint")' in activity
    assert "TlsPin.normaliseFingerprint(serverTls)" in activity
    capture = (
        root / "src" / "lab" / "penrose" / "remoteagent" / "CaptureService.java"
    ).read_text(encoding="utf-8")
    assert "EXTRA_LAN_TLS_FINGERPRINT" in capture


class _ApiServer:
    def __init__(self, tmp_path, service):
        self.server = build_server(
            "127.0.0.1", 0, tmp_path / "qr-api.sqlite3", remote=service
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def request(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                return response.status, json.loads(response.read())
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


def test_http_qr_routes_complete_the_full_enrollment_and_handshake(tmp_path, monkeypatch):
    service = make_service(tmp_path)
    monkeypatch.setenv("PENROSE_ENV", "development")
    monkeypatch.setenv("PENROSE_QR_DEV_ACCESS", "1")
    monkeypatch.setenv("PENROSE_WORKSTATION_URL", "http://192.168.1.50:8765")
    api = _ApiServer(tmp_path, service)
    try:
        status, payload = api.request("GET", "/api/remote/status")
        assert status == 200
        assert isinstance(payload["lan_addresses"], list)

        status, created = api.request(
            "POST", "/api/remote/qr-sessions", {"consent": True}
        )
        assert status == 201
        session = created["session"]
        enrollment = created["enrollment"]
        assert session["state"] == "awaiting_device"
        assert enrollment["state"] == "waiting"
        assert enrollment["payload"]["endpoint"] == "http://192.168.1.50:8765"
        assert len(enrollment["payload"]["tls_fingerprint"]) == 64
        assert enrollment["qr_data_url"].startswith("data:image/png;base64,")
        assert enrollment["deep_link"].startswith("penrose://enroll?")
        session_id = session["session_id"]
        attempt_id = enrollment["attempt_id"]

        status, redeemed = api.request(
            "POST",
            "/api/remote/enrollment/redeem",
            {
                "attempt_id": attempt_id,
                "session_id": session_id,
                "token": enrollment["payload"]["token"],
            },
        )
        assert status == 200 and redeemed["state"] == "redeemed"
        assert redeemed["session_token"] == session["session_token"]

        status, state = api.request(
            "GET", f"/api/remote/sessions/{session_id}/qr/{attempt_id}/status"
        )
        assert status == 200 and state["state"] == "redeemed"

        # The redeem endpoint is single use.
        second_redeem = api.request(
            "POST",
            "/api/remote/enrollment/redeem",
            {
                "attempt_id": attempt_id,
                "session_id": session_id,
                "token": enrollment["payload"]["token"],
            },
        )
        assert second_redeem[0] == 400

        rendezvous = service._sessions[session_id].lan_listener
        port = rendezvous.port
        agent = connect_agent(
            port, hello_message(session["session_token"], session_id),
            pin=enrollment["payload"]["tls_fingerprint"],
        )
        try:
            deadline = time.monotonic() + 6.0
            live = {}
            while time.monotonic() < deadline:
                status, live = api.request("GET", f"/api/remote/sessions/{session_id}")
                if live.get("state") == "streaming":
                    break
                time.sleep(0.02)
            assert live.get("state") == "streaming", (
                f"state={live.get('state')!r} reason={live.get('state_reason')!r}"
            )
            status, live = api.request("GET", f"/api/remote/sessions/{session_id}")
            assert live["state"] == "streaming"
            assert live["device"]["model"] == "SM-M135FU"
            assert live["device"]["battery"]["level"] == 67
            status, state = api.request(
                "GET", f"/api/remote/sessions/{session_id}/qr/{attempt_id}/status"
            )
            assert status == 200 and state["state"] == "connected"
        finally:
            agent.close()

        status, stopped = api.request(
            "POST", f"/api/remote/sessions/{session_id}/stop", {"reason": "technician_stop"}
        )
        assert status == 200 and stopped["state"] == "stopped"
    finally:
        api.close()


def test_development_workstation_access_works_without_login_after_users_exist(
    tmp_path, monkeypatch
):
    monkeypatch.setenv("PENROSE_ENV", "development")
    monkeypatch.setenv("PENROSE_QR_DEV_ACCESS", "1")
    monkeypatch.setenv("PENROSE_WORKSTATION_URL", "http://192.168.1.50:8765")
    service = make_service(tmp_path)
    api = _ApiServer(tmp_path, service)
    try:
        # Simulate a configured installation: anonymous legacy access is no
        # longer available once the first user has been created.
        api.server.security.bootstrap_admin(
            username="devadmin",
            password="PenroseDevPassword123",
            display_name="Development Admin",
        )
        status, payload = api.request("GET", "/api/remote/status")
        assert status == 200
        assert payload["enabled"] is True

        status, payload = api.request("GET", "/api/remote/evidence?limit=20")
        assert status == 200
        assert payload == {"evidence": [], "count": 0}

        status, payload = api.request(
            "POST", "/api/remote/qr-sessions", {"consent": True}
        )
        assert status == 201
        assert payload["session"]["state"] == "awaiting_device"
        assert payload["enrollment"]["qr_data_url"].startswith(
            "data:image/png;base64,"
        )
        service.stop(
            {"actor": "penrose-development-workstation", "role": "technician"},
            payload["session"]["session_id"],
            reason="technician_stopped",
        )
    finally:
        api.close()


@pytest.mark.parametrize(
    ("environment", "dev_flag"),
    [("production", "1"), ("development", "0")],
)
def test_development_workstation_bypass_fails_closed(
    tmp_path, monkeypatch, environment, dev_flag
):
    monkeypatch.setenv("PENROSE_ENV", environment)
    monkeypatch.setenv("PENROSE_QR_DEV_ACCESS", dev_flag)
    service = make_service(tmp_path)
    api = _ApiServer(tmp_path, service)
    try:
        api.server.security.bootstrap_admin(
            username="devadmin",
            password="PenroseDevPassword123",
            display_name="Development Admin",
        )
        status, payload = api.request("GET", "/api/remote/status")
        assert status == 403
        assert "authentication is required" in payload["error"]
    finally:
        api.close()


def test_favicon_route_returns_svg(tmp_path):
    service = make_service(tmp_path)
    api = _ApiServer(tmp_path, service)
    try:
        with urllib.request.urlopen(api.base + "/favicon.ico", timeout=5) as response:
            body = response.read()
            assert response.status == 200
            assert response.headers.get_content_type() == "image/svg+xml"
            assert b"<svg" in body
    finally:
        api.close()



def test_browser_only_qr_session_pairs_without_android_agent(tmp_path, monkeypatch):
    monkeypatch.setenv("PENROSE_WORKSTATION_URL", "https://penrose.example")
    service = make_service(tmp_path)
    api = _ApiServer(tmp_path, service)
    try:
        status, created = api.request(
            "POST", "/api/remote/browser-sessions", {"consent": True}
        )
        assert status == 201
        session = created["session"]
        enrollment = created["enrollment"]
        assert enrollment["browser_url"].startswith(
            "https://penrose.example/mobile-connect#"
        )
        assert enrollment["qr_data_url"].startswith("data:image/png;base64,")
        query = parse_qs(urlsplit(enrollment["browser_url"]).fragment)
        status, paired = api.request(
            "POST",
            "/api/remote/browser/redeem",
            {"attempt_id": enrollment["attempt_id"], "token": query["token"][0]},
        )
        assert status == 200
        assert paired["state"] == "paired"
        assert "session_token" not in paired
        status, report = api.request(
            "POST",
            "/api/remote/browser/profile",
            {
                "attempt_id": enrollment["attempt_id"],
                "browser_token": paired["browser_token"],
                "profile": {
                    "platform": "Android",
                    "screen_width": 412,
                    "screen_height": 915,
                    "touch_points": 10,
                },
            },
        )
        assert status == 200
        assert report["profile"]["platform"] == "Android"
        status, state = api.request(
            "GET",
            f"/api/remote/sessions/{session['session_id']}/browser-qr/"
            f"{enrollment['attempt_id']}/status",
        )
        assert status == 200
        assert state["state"] == "paired"
        assert state["profile"]["screen_width"] == 412
    finally:
        api.close()



def test_mobile_connect_page_is_allowlisted_and_explains_browser_limits():
    from pathlib import Path
    root = Path(__file__).parents[1] / "app" / "api" / "static"
    page = (root / "mobile_connect.html").read_text(encoding="utf-8")
    routes = (root.parent / "routes" / "pages.py").read_text(encoding="utf-8")
    assert '"/mobile-connect": ("mobile_connect.html"' in routes
    assert 'location.hash.slice(1)' in page
    assert 'navigator.userAgent' in page
    assert "no app installation" in page.lower()
    assert "IMEI" in page and "unrestricted screen capture" in page
