"""Authenticated loopback HTTP server for the workstation Device Agent."""

from __future__ import annotations

import hmac
import ipaddress
import json
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse

from app.device_agent.service import DeviceAgentService

MAX_RESPONSE_BYTES = 2 * 1024 * 1024


def validate_loopback_host(host: str) -> str:
    """Reject non-loopback bind addresses; LAN exposure is not implemented."""
    value = str(host or "").strip()
    if not value:
        raise ValueError("a loopback bind address is required")
    try:
        address = ipaddress.ip_address(value)
    except ValueError as exc:
        raise ValueError("Device Agent must bind to an IP loopback address") from exc
    if not address.is_loopback:
        raise ValueError("Device Agent may only bind to a loopback address")
    return value


def _handler_for(service: DeviceAgentService, token: str):
    class DeviceAgentHandler(BaseHTTPRequestHandler):
        server_version = "PenroseDeviceAgent/0.1"

        def log_message(self, fmt, *args):
            # Do not log request headers, bearer tokens, or device identifiers.
            return

        def _send(self, status: int, payload: dict):
            raw = json.dumps(payload, separators=(",", ":")).encode("utf-8")
            if len(raw) > MAX_RESPONSE_BYTES:
                status = 500
                raw = b'{"error":"response_too_large"}'
            self.send_response(status)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(raw)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.end_headers()
            self.wfile.write(raw)

        def do_GET(self):
            supplied = self.headers.get("Authorization", "")
            scheme, _, credential = supplied.partition(" ")
            if scheme.lower() != "bearer" or not hmac.compare_digest(
                credential.strip(), token
            ):
                self._send(401, {"error": "unauthorized"})
                return

            path = urlparse(self.path).path.rstrip("/") or "/"
            if path == "/health":
                self._send(200, service.health())
            elif path == "/v1/capabilities":
                self._send(200, service.capabilities())
            elif path == "/v1/devices":
                self._send(200, service.discover_devices())
            else:
                self._send(404, {"error": "not_found"})

        def do_POST(self):
            self._send(405, {"error": "method_not_allowed"})

        def do_PUT(self):
            self._send(405, {"error": "method_not_allowed"})

        def do_DELETE(self):
            self._send(405, {"error": "method_not_allowed"})

    return DeviceAgentHandler


class DeviceAgentHTTPServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def build_device_agent_server(
    host="127.0.0.1",
    port=8766,
    *,
    token: str,
    service=None,
):
    bind_host = validate_loopback_host(host)
    secret = str(token or "")
    if len(secret) < 32:
        raise ValueError("Device Agent bearer token must contain at least 32 characters")
    if not 0 <= int(port) <= 65535:
        raise ValueError("port must be between 0 and 65535")
    return DeviceAgentHTTPServer(
        (bind_host, int(port)),
        _handler_for(service or DeviceAgentService(), secret),
    )
