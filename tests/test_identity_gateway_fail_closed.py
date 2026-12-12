"""End-to-end tests for the API gateway to Identity Service boundary."""

import json
import threading
import urllib.error
import urllib.request

from app.api.application import build_server
from app.core.database import init_db
from app.identity_service.client import IdentityServiceClient
from app.identity_service.server import build_identity_server
from app.services.security import SecurityWorkspaceService


SERVICE_TOKEN = "gateway-integration-service-token-at-least-32-chars"
PASSWORD = "CorrectHorseBattery9!"


def _api_request(base, path, *, payload=None, session_token=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    headers = {"Content-Type": "application/json"}
    if session_token:
        headers["X-Session-Token"] = session_token
    request = urllib.request.Request(
        base + path, data=data, headers=headers,
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(request, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_api_gateway_uses_separate_identity_process(tmp_path):
    db_path = tmp_path / "gateway-identity.sqlite3"
    init_db(db_path)
    identity = build_identity_server(
        "127.0.0.1", 0, service_token=SERVICE_TOKEN,
        service=SecurityWorkspaceService(db_path),
    )
    identity_thread = threading.Thread(target=identity.serve_forever, daemon=True)
    identity_thread.start()
    identity_host, identity_port = identity.server_address
    client = IdentityServiceClient(
        f"http://{identity_host}:{identity_port}", SERVICE_TOKEN
    )
    api = build_server(
        "127.0.0.1", 0, db_path, identity_client=client
    )
    api_thread = threading.Thread(target=api.serve_forever, daemon=True)
    api_thread.start()
    api_host, api_port = api.server_address
    base = f"http://{api_host}:{api_port}"
    try:
        status, created = _api_request(
            base, "/api/auth/bootstrap",
            payload={"username": "admin", "password": PASSWORD},
        )
        assert status == 201
        assert created["token"]

        status, login = _api_request(
            base, "/api/auth/login",
            payload={"username": "admin", "password": PASSWORD},
        )
        assert status == 200
        token = login["token"]

        status, permissions = _api_request(
            base, "/api/auth/permissions", session_token=token
        )
        assert status == 200
        assert permissions["role"] == "administrator"
        assert "user.manage" in permissions["permissions"]

        status, logout = _api_request(
            base, "/api/auth/logout", payload={}, session_token=token
        )
        assert status == 200
        assert logout["invalidated"] is True

        status, denied = _api_request(
            base, "/api/auth/permissions", session_token=token
        )
        assert status == 403
        assert "error" in denied
    finally:
        api.shutdown()
        api.server_close()
        api_thread.join(timeout=2)
        identity.shutdown()
        identity.server_close()
        identity_thread.join(timeout=2)



def test_gateway_fails_closed_when_identity_service_is_unavailable(tmp_path):
    db_path = tmp_path / "gateway-fail-closed.sqlite3"
    init_db(db_path)
    client = IdentityServiceClient(
        "http://127.0.0.1:1", SERVICE_TOKEN, timeout=0.2
    )
    api = build_server(
        "127.0.0.1", 0, db_path, identity_client=client
    )
    thread = threading.Thread(target=api.serve_forever, daemon=True)
    thread.start()
    host, port = api.server_address
    try:
        status, payload = _api_request(
            f"http://{host}:{port}", "/api/auth/status"
        )
        assert status == 503
        assert payload["error"] == "Identity Service is unavailable"
    finally:
        api.shutdown()
        api.server_close()
        thread.join(timeout=2)
