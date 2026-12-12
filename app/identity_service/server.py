"""HTTP boundary for Penrose identity, sessions and role resolution."""
from __future__ import annotations

import hmac
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from sqlalchemy.exc import SQLAlchemyError

from app.services.security import SecurityWorkspaceService
from app.services.security.email_accounts import EmailDeliveryError

MAX_BODY_BYTES = 64 * 1024


def _loopback(host):
    try:
        address = ipaddress.ip_address(str(host).strip())
    except ValueError as exc:
        raise ValueError("Identity Service must bind to a loopback IP address") from exc
    if not address.is_loopback:
        raise ValueError("Identity Service may only bind to loopback")
    return str(host).strip()

def _handler(service, service_token):
    class Handler(BaseHTTPRequestHandler):
        server_version = "PenroseIdentity/0.1"
        def log_message(self, fmt, *args):
            return
        def _send(self, status, payload):
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)
        def _authorised(self):
            scheme, _, value = self.headers.get("Authorization", "").partition(" ")
            return scheme.lower() == "bearer" and hmac.compare_digest(value.strip(), service_token)
        def _body(self):
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                raise ValueError("invalid content length")
            if length < 0 or length > MAX_BODY_BYTES:
                raise ValueError("request body exceeds limit")
            raw = self.rfile.read(length) if length else b"{}"
            payload = json.loads(raw.decode("utf-8"))
            if not isinstance(payload, dict):
                raise TypeError("JSON object required")
            return payload
        def do_GET(self):
            if not self._authorised():
                self._send(401, {"error": "unauthorized"})
                return
            if self.path.rstrip("/") == "/health":
                self._send(200, {"status": "ok", "service": "penrose-identity", "api_version": "v1"})
            elif self.path.rstrip("/") == "/v1/auth/status":
                self._send(200, service.auth_status())
            elif self.path.rstrip("/") == "/v1/identity/capabilities":
                self._send(200, {"service": "identity", "api_version": "v1", "operations": ["bootstrap", "login", "logout", "resolve", "permissions", "change_password", "register_email", "verify_email"], "email_verification": "10_minute_one_time_code", "account_email_binding": "verified"})
            else:
                self._send(404, {"error": "not_found"})
        def do_POST(self):
            if not self._authorised():
                self._send(401, {"error": "unauthorized"})
                return
            try:
                body = self._body()
                path = self.path.rstrip("/")
                if path == "/v1/auth/bootstrap":
                    result = service.bootstrap_admin(username=body.get("username"), password=body.get("password"), display_name=body.get("display_name") or "Local Administrator", actor="identity-service")
                    self._send(201, result)
                elif path == "/v1/auth/login":
                    try:
                        result = service.login(body.get("username"), body.get("password"))
                    except PermissionError:
                        self._send(401, {"error": "invalid_credentials"})
                        return
                    self._send(200, result)
                elif path == "/v1/auth/logout":
                    result = service.logout(body.get("session_token"), actor="identity-service")
                    self._send(200, result)
                elif path == "/v1/auth/resolve":
                    identity = service.resolve(token=body.get("session_token"), allow_legacy=False)
                    self._send(200, {key: value for key, value in identity.items() if key != "token"})
                elif path == "/v1/auth/permissions":
                    result = service.permissions(token=body.get("session_token"), allow_legacy=False)
                    result.pop("token", None)
                    self._send(200, result)
                elif path == "/v1/auth/register":
                    result = service.register_email_account(
                        username=body.get("username"), email=body.get("email"),
                        password=body.get("password"), display_name=body.get("display_name", ""),
                    )
                    self._send(202, result)
                elif path == "/v1/auth/verify-email":
                    result = service.verify_email_account(email=body.get("email"), code=body.get("code"))
                    self._send(201, result)
                elif path == "/v1/auth/password":
                    result = service.change_password(
                        body.get("session_token"),
                        body.get("current_password"),
                        body.get("new_password"),
                    )
                    self._send(200, result)
                else:
                    self._send(404, {"error": "not_found"})
            except PermissionError as exc:
                self._send(403, {"error": str(exc)})
            except (ValueError, TypeError) as exc:
                self._send(400, {"error": str(exc)})
            except EmailDeliveryError as exc:
                self._send(503, {"error": str(exc)})
            except SQLAlchemyError:
                self._send(503, {"error": "identity_storage_unavailable"})
    return Handler

class IdentityHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

def build_identity_server(host="127.0.0.1", port=8767, *, service_token, service=None):
    bind_host = _loopback(host)
    secret = str(service_token or "")
    if len(secret) < 32:
        raise ValueError("identity service token must contain at least 32 characters")
    if not 0 <= int(port) <= 65535:
        raise ValueError("port must be between 0 and 65535")
    return IdentityHTTPServer((bind_host, int(port)), _handler(service or SecurityWorkspaceService(), secret))
