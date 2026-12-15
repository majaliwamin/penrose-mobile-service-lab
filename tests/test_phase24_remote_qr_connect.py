"""Automated coverage for Phase 24 QR connection attempts.

Covers: auth-required generation, payload fields/no secrets, valid SVG QR
output for a known payload, valid redeem, expired/reused/malformed/wrong-token
rejection, regenerate/cancel invalidation, and that the existing USB/manual
wireless ADB connect path still works.

Physical Android verification is not performed by this test module.
"""

from __future__ import annotations

import json
import threading
import urllib.error
import urllib.request

import pytest

from app.api.server import build_server
from app.services.connectivity.validation import stable_device_id
from app.services.remote_workstation.qr import (
    ATTEMPT_TTL_SECONDS,
    QRAttemptRejected,
    QRConnectService,
)
from app.services.remote_workstation.session import RemoteWorkstationService
from app.services.remote_workstation.config import RemoteWorkstationConfig

from tests.test_phase24_remote_workstation import FakeADB, IDENTITY, SERIAL, DEVICE_REF  # noqa: F401


def make_remote(tmp_path, *, enabled=True):
    config = RemoteWorkstationConfig(enabled=enabled, evidence_root=tmp_path / "evidence")
    adb = FakeADB()
    service = RemoteWorkstationService(config=config, adb=adb)
    return service, adb


def make_server(tmp_path, monkeypatch, *, enabled=True, dev_no_auth=False):
    monkeypatch.setenv("PENROSE_PHASE24_REMOTE_WORKSTATION", "1" if enabled else "0")
    monkeypatch.setenv("PENROSE_DEV_NO_AUTH", "1" if dev_no_auth else "0")
    monkeypatch.setenv("PENROSE_SECURITY_TOKEN_TTL_SECONDS", "3600")
    monkeypatch.setenv("PENROSE_DEPLOYMENT_MODE", "production")
    from app.services.remote_workstation.config import RemoteWorkstationConfig
    from app.services.remote_workstation.session import RemoteWorkstationService
    from app.services.remote_workstation.qr import QRConnectService
    from app.services.connectivity.service import ConnectivityWorkspaceService
    from app.services.security import SecurityWorkspaceService
    from app.services.firmware.workspace import FirmwareWorkspaceService
    from app.services.diagnostics import DiagnosticsWorkspaceService
    from app.services.repair import RepairWorkspaceService
    from app.services.quality import QualityWorkspaceService
    from app.services.dashboard import DashboardService

    db_path = tmp_path / "lab.db"
    workspace = FirmwareWorkspaceService(db_path)
    diagnostics = DiagnosticsWorkspaceService(db_path)
    repair = RepairWorkspaceService(db_path, diagnostics=diagnostics, firmware=workspace)
    quality = QualityWorkspaceService(db_path, diagnostics=diagnostics, repair=repair)
    security = SecurityWorkspaceService(db_path)
    connectivity = ConnectivityWorkspaceService(db_path, audit=security.audit, rbac=security.rbac)
    dashboard = DashboardService(db_path=db_path, diagnostics=diagnostics, security=security, connectivity=connectivity)
    remote = RemoteWorkstationService(
        db_path,
        config=RemoteWorkstationConfig(enabled=enabled, evidence_root=tmp_path / "evidence"),
        adb=FakeADB(),
        audit=security.audit,
        rbac=security.rbac,
        diagnostics=diagnostics,
    )
    remote_qr = QRConnectService(remote_service=remote, connectivity_service=connectivity)
    server = build_server("127.0.0.1", 0, db_path=db_path, diagnostics=diagnostics,
                          repair=repair, quality=quality, security=security,
                          dashboard=dashboard, connectivity=connectivity,
                          remote=remote, remote_qr=remote_qr)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    base = f"http://{host}:{port}"
    return server, base, remote, remote_qr, security


def request_json(method, url, payload=None, token=None):
    data = None if payload is None else json.dumps(payload).encode("utf-8")
    headers = {}
    if payload is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["X-Session-Token"] = token
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            raw = resp.read()
            return resp.status, json.loads(raw.decode("utf-8")) if raw else None
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        body = json.loads(raw.decode("utf-8")) if raw else {}
        return exc.code, body


def login(base, security, username="techqr", password="Passw0rd!123", role="technician"):
    # create user directly
    security.create_user(username=username, password=password, role=role, actor="admin")
    status, data = request_json("POST", base + "/api/auth/login", {"username": username, "password": password})
    assert status == 200
    return data["token"]


class TestQRConnectService:
    def test_create_returns_payload_without_secrets(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        # without connectivity service, _require allows identity present
        attempt = qr.create({"actor": "tech-1", "role": "technician"}, session_id=None, base_url="http://127.0.0.1:8765")
        assert attempt["attempt_id"].startswith("qr-")
        assert attempt["state"] == "pending"
        assert attempt["expires_in_seconds"] <= ATTEMPT_TTL_SECONDS
        assert "token" not in attempt
        assert "qr_payload" in attempt
        assert "t=" in attempt["qr_payload"]
        assert attempt["qr_payload"].startswith("http://127.0.0.1:8765/remote/connect/")
        assert attempt["qr_svg"].startswith("<svg") or attempt["qr_svg"].startswith("<?xml")
        # status must not leak token
        status = qr.status({"actor": "tech-1", "role": "technician"}, attempt["attempt_id"])
        assert "token" not in status
        assert "qr_payload" not in status
        assert "qr_svg" not in status

    def test_qr_svg_is_real_scannable_svg(self, tmp_path):
        import io

        import segno

        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        attempt = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        svg = attempt["qr_svg"]
        assert "<svg" in svg
        assert "</svg>" in svg
        # contains rect/path elements typical of QR modules
        assert ("<rect" in svg) or ("<path" in svg)
        # Re-render the exact payload with the known QR library: identical SVG
        # proves the returned SVG encodes that payload deterministically.
        expected = segno.make(attempt["qr_payload"], error="m")
        buff = io.BytesIO()
        expected.save(
            buff, kind="svg", xmldecl=False, svgns=True, scale=6, border=2,
            dark="#111827", light="#ffffff",
        )
        assert svg == buff.getvalue().decode("utf-8")
        assert len(expected.matrix) > 10

    def test_redeem_valid(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        # extract token from payload
        token = created["qr_payload"].split("t=", 1)[1]
        redeemed = qr.redeem(created["attempt_id"], token, source_ip="192.168.1.55")
        assert redeemed["state"] == "waiting_for_device"
        assert redeemed["redeemed"] is True
        # idempotent
        redeemed2 = qr.redeem(created["attempt_id"], token)
        assert redeemed2["state"] == "waiting_for_device"

    def test_reject_wrong_token(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        with pytest.raises(QRAttemptRejected):
            qr.redeem(created["attempt_id"], "wrong-token")

    def test_reject_expired(self, tmp_path, monkeypatch):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        token = created["qr_payload"].split("t=", 1)[1]
        # force expiry
        attempt = qr._attempts[created["attempt_id"]]
        attempt.expires_monotonic = 0
        with pytest.raises(QRAttemptRejected) as exc:
            qr.redeem(created["attempt_id"], token)
        assert "expired" in str(exc.value).lower()

    def test_cancel_invalidates(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        token = created["qr_payload"].split("t=", 1)[1]
        qr.cancel({"actor": "tech-1", "role": "technician"}, created["attempt_id"])
        with pytest.raises(QRAttemptRejected) as exc:
            qr.redeem(created["attempt_id"], token)
        assert "cancelled" in str(exc.value).lower()

    def test_regenerate_invalidates_old(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        old_token = created["qr_payload"].split("t=", 1)[1]
        new = qr.regenerate({"actor": "tech-1", "role": "technician"}, created["attempt_id"], base_url="http://127.0.0.1:8765")
        assert new["attempt_id"] != created["attempt_id"]
        with pytest.raises(QRAttemptRejected):
            qr.redeem(created["attempt_id"], old_token)
        new_token = new["qr_payload"].split("t=", 1)[1]
        redeemed = qr.redeem(new["attempt_id"], new_token)
        assert redeemed["state"] == "waiting_for_device"

    def test_complete_with_device_opens_real_session(self, tmp_path):
        remote, adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        token = created["qr_payload"].split("t=", 1)[1]
        qr.redeem(created["attempt_id"], token)
        result = qr.complete_with_device({"actor": "tech-1", "role": "technician"}, created["attempt_id"])
        assert result["state"] == "connected"
        assert result["device_ref"] == DEVICE_REF
        assert result["remote_session_id"]
        # session actually exists
        session = remote.refresh({"actor": "tech-1", "role": "technician"}, result["remote_session_id"])
        assert session["session_id"] == result["remote_session_id"]

    def test_session_bound_qr_uses_same_active_session(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        session = remote.connect(IDENTITY, DEVICE_REF, consent=True)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create(
            IDENTITY, session_id=session["session_id"],
            base_url="http://127.0.0.1:8765",
        )
        assert created["attempt_id"].startswith("qr-")
        # wrong actor cannot create a QR bound to this session
        with pytest.raises(PermissionError):
            qr.create(
                {"actor": "tech-2", "role": "technician"},
                session_id=session["session_id"],
            )
        token = created["qr_payload"].split("t=", 1)[1]
        qr.redeem(created["attempt_id"], token)
        result = qr.complete_with_device(IDENTITY, created["attempt_id"])
        assert result["remote_session_id"] == session["session_id"]

    def test_public_status_requires_token_even_after_connect(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        token = created["qr_payload"].split("t=", 1)[1]
        qr.redeem(created["attempt_id"], token)
        qr.complete_with_device({"actor": "tech-1", "role": "technician"}, created["attempt_id"])
        # token still proves possession on the phone confirmation page
        assert qr.status_for_token(created["attempt_id"], token)["state"] == "connected"
        # attempt id alone is not enough
        with pytest.raises(QRAttemptRejected):
            qr.status_for_token(created["attempt_id"], "")
        # redeemed token cannot be reused to confirm again
        with pytest.raises(QRAttemptRejected):
            qr.redeem(created["attempt_id"], token)

    def test_cannot_complete_before_redeem(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        with pytest.raises(QRAttemptRejected):
            qr.complete_with_device({"actor": "tech-1", "role": "technician"}, created["attempt_id"])

    def test_wrong_session_actor_rejected(self, tmp_path):
        remote, _adb = make_remote(tmp_path)
        qr = QRConnectService(remote_service=remote, connectivity_service=None)
        created = qr.create({"actor": "tech-1", "role": "technician"}, base_url="http://127.0.0.1:8765")
        # another actor cannot see status
        with pytest.raises(PermissionError):
            qr.status({"actor": "tech-2", "role": "technician"}, created["attempt_id"])


class TestQRConnectHTTP:
    def test_auth_required_for_create(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, security = make_server(tmp_path, monkeypatch)
        try:
            # invalid token denied
            status, body = request_json("POST", base + "/api/remote/qr", {}, token="bad-token")
            assert status in (401, 403)
            # auditor role has diagnostics.view but lacks diagnostics.run/connect permission
            security.create_user(username="auditor1", password="Passw0rd!123", role="auditor", actor="admin")
            status, data = request_json("POST", base + "/api/auth/login", {"username": "auditor1", "password": "Passw0rd!123"})
            assert status == 200
            viewer_token = data["token"]
            status, body = request_json("POST", base + "/api/remote/qr", {}, token=viewer_token)
            assert status in (401, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_dev_no_auth_allows_qr_without_login(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, _security = make_server(
            tmp_path, monkeypatch, dev_no_auth=True
        )
        try:
            status, created = request_json("POST", base + "/api/remote/qr", {})
            assert status == 201
            assert created["state"] == "pending"
            status, _ = request_json("GET", base + "/api/remote/status")
            assert status == 200
            # an explicitly invalid token is still rejected
            status, _ = request_json(
                "POST", base + "/api/remote/qr", {}, token="bad-token"
            )
            assert status in (401, 403)
        finally:
            server.shutdown()
            server.server_close()

    def test_feature_disabled_blocks_qr_create(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, security = make_server(tmp_path, monkeypatch, enabled=False)
        try:
            token = login(base, security)
            status, body = request_json("POST", base + "/api/remote/qr", {}, token=token)
            assert status == 409
            assert "disabled" in (body.get("error") or "").lower()
        finally:
            server.shutdown()
            server.server_close()

    def test_http_create_status_redeem_and_public_status(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, security = make_server(tmp_path, monkeypatch)
        try:
            token = login(base, security)
            status, created = request_json("POST", base + "/api/remote/qr", {}, token=token)
            assert status == 201
            assert created["state"] == "pending"
            assert "qr_svg" in created
            assert "<svg" in created["qr_svg"]
            attempt_id = created["attempt_id"]
            qr_token = created["qr_payload"].split("t=", 1)[1]

            # status (auth)
            status, got = request_json("GET", base + f"/api/remote/qr/{attempt_id}/status", token=token)
            assert status == 200
            assert got["state"] == "pending"
            assert "token" not in got

            # public status (token)
            status, pub = request_json("GET", base + f"/api/remote/qr/{attempt_id}/public-status?t={qr_token}")
            assert status == 200
            assert pub["state"] == "pending"

            # redeem (no auth, token in body)
            status, redeemed = request_json("POST", base + f"/api/remote/qr/{attempt_id}/redeem", {"token": qr_token})
            assert status == 200
            assert redeemed["state"] == "waiting_for_device"

            # bad token public status
            status, bad = request_json("GET", base + f"/api/remote/qr/{attempt_id}/public-status?t=wrong")
            assert status == 409
        finally:
            server.shutdown()
            server.server_close()

    def test_cancel_and_regenerate_http(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, security = make_server(tmp_path, monkeypatch)
        try:
            token = login(base, security)
            _, created = request_json("POST", base + "/api/remote/qr", {}, token=token)
            attempt_id = created["attempt_id"]
            qr_token = created["qr_payload"].split("t=", 1)[1]

            status, cancelled = request_json("POST", base + f"/api/remote/qr/{attempt_id}/cancel", {}, token=token)
            assert status == 200
            assert cancelled["state"] == "cancelled"
            # redeem fails
            status, body = request_json("POST", base + f"/api/remote/qr/{attempt_id}/redeem", {"token": qr_token})
            assert status == 409

            # regenerate
            _, created2 = request_json("POST", base + "/api/remote/qr", {}, token=token)
            status, regen = request_json("POST", base + f"/api/remote/qr/{created2['attempt_id']}/regenerate", {}, token=token)
            assert status == 200
            assert regen["state"] == "pending"
            assert regen["attempt_id"] != created2["attempt_id"]
        finally:
            server.shutdown()
            server.server_close()

    def test_connect_page_served(self, tmp_path, monkeypatch):
        server, base, _remote, _qr, security = make_server(tmp_path, monkeypatch)
        try:
            token = login(base, security)
            _, created = request_json("POST", base + "/api/remote/qr", {}, token=token)
            attempt_id = created["attempt_id"]
            qr_token = created["qr_payload"].split("t=", 1)[1]
            req = urllib.request.Request(base + f"/remote/connect/{attempt_id}?t={qr_token}")
            with urllib.request.urlopen(req, timeout=5) as resp:
                html = resp.read().decode("utf-8")
            assert "Connect this phone to Penrose" in html
            assert "Confirm connection request" in html
            # token should not be hardcoded in HTML (it is read from location.search in JS)
            assert qr_token not in html
        finally:
            server.shutdown()
            server.server_close()


class TestQRLogging:
    def test_request_log_redacts_one_time_token(self, monkeypatch):
        from app.api.handler import FirmwareAPIHandler
        import app.api.handler as handler_module

        handler = object.__new__(FirmwareAPIHandler)
        handler.client_address = ("127.0.0.1", 55555)
        seen = []
        monkeypatch.setattr(handler_module, "_log", type("Log", (), {"info": staticmethod(lambda *a, **k: seen.append(a))})())
        handler.log_message("%s", "GET /api/remote/qr/qr-abc/public-status?t=supersecret HTTP/1.1")
        assert seen
        rendered = " ".join(str(part) for part in seen[-1])
        assert "supersecret" not in rendered
        assert "[redacted]" in rendered
