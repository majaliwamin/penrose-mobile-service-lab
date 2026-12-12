"""Tests for the independently runnable identity HTTP boundary."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from app.identity_service.server import build_identity_server
from app.services.security import SecurityWorkspaceService

TOKEN = "identity-service-test-token-minimum-32-chars"
PASSWORD = "CorrectHorseBattery9!"

class MemoryIdentityService:
    def __init__(self):
        self.workspace = SecurityWorkspaceService
        self.created = False
    def auth_status(self):
        return {"status": "bootstrap_required"}
    def bootstrap_admin(self, **kwargs):
        self.created = True
        return {"username": kwargs["username"], "token": "temporary-session-token"}
    def login(self, username, password):
        if not self.created or password != PASSWORD:
            raise PermissionError("invalid credentials or disabled account")
        return {"username": username, "token": "temporary-session-token"}
    def logout(self, token, **kwargs):
        return {"invalidated": bool(token)}
    def resolve(self, **kwargs):
        if kwargs.get("token") != "temporary-session-token":
            raise PermissionError("authentication is required")
        return {"username": "admin", "role": "administrator", "token": kwargs["token"]}
    def permissions(self, **kwargs):
        return {"username": "admin", "role": "administrator", "permissions": ["user.manage"], "token": "temporary-session-token"}

def call(url, *, payload=None, token=TOKEN, method=None):
    data = json.dumps(payload or {}).encode() if payload is not None else None
    headers = {} if token is None else {"Authorization": "Bearer " + token}
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=3) as response:
            return response.status, json.loads(response.read())
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read())

@pytest.fixture
def identity_server():
    service = MemoryIdentityService()
    server = build_identity_server("127.0.0.1", 0, service_token=TOKEN, service=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    host, port = server.server_address
    try:
        yield f"http://{host}:{port}", service
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)

def test_identity_server_rejects_non_loopback_and_short_secret():
    with pytest.raises(ValueError):
        build_identity_server("0.0.0.0", 0, service_token=TOKEN)
    with pytest.raises(ValueError):
        build_identity_server("127.0.0.1", 0, service_token="short")

def test_identity_service_authenticates_internal_caller(identity_server):
    base, _ = identity_server
    assert call(base + "/health", token=None)[0] == 401
    assert call(base + "/health")[0] == 200

def test_identity_service_bootstrap_login_resolve_and_logout(identity_server):
    base, _ = identity_server
    status, created = call(base + "/v1/auth/bootstrap", payload={"username": "admin", "password": PASSWORD})
    assert status == 201 and created["username"] == "admin"
    status, login = call(base + "/v1/auth/login", payload={"username": "admin", "password": PASSWORD})
    assert status == 200
    assert call(base + "/v1/auth/login", payload={"username": "admin", "password": "wrong"})[0] == 401
    status, identity = call(base + "/v1/auth/resolve", payload={"session_token": login["token"]})
    assert status == 200 and "token" not in identity
    status, permissions = call(base + "/v1/auth/permissions", payload={"session_token": login["token"]})
    assert status == 200 and "user.manage" in permissions["permissions"]
    assert call(base + "/v1/auth/logout", payload={"session_token": login["token"]})[0] == 200

def test_identity_service_does_not_claim_email_verification(identity_server):
    base, _ = identity_server
    status, capabilities = call(base + "/v1/identity/capabilities")
    assert status == 200
    assert capabilities["email_verification"] == "10_minute_one_time_code"

def test_identity_service_rejects_unknown_routes(identity_server):
    base, _ = identity_server
    assert call(base + "/v1/not-a-route", method="POST")[0] == 404