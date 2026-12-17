"""Narrow HTTP gateway for browser-only QR pairing behind an HTTPS tunnel.

Only the mobile consent page and its two bounded pairing POST routes are
forwarded to the local Penrose API. All other paths and methods are denied.
The gateway listens on loopback and is intended as the cloudflared origin.
"""
import http.client
import ipaddress
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit

UPSTREAM_HOST = "127.0.0.1"
UPSTREAM_PORT = int(os.environ.get("PENROSE_BROWSER_GATEWAY_UPSTREAM_PORT", "8765"))
GATEWAY_HOST = "127.0.0.1"
GATEWAY_PORT = int(os.environ.get("PENROSE_BROWSER_GATEWAY_PORT", "8766"))
MAX_BODY_BYTES = 16 * 1024
ALLOWED = {
    ("GET", "/mobile-connect"),
    ("POST", "/api/remote/browser/redeem"),
    ("POST", "/api/remote/browser/profile"),
    ("POST", "/api/remote/enrollment/redeem"),
    ("POST", "/api/find-my-phone/agent/pair"),
    ("POST", "/api/find-my-phone/agent/heartbeat"),
    ("POST", "/api/find-my-phone/agent/location"),
}
AGENT_AUTH_ROUTES = {
    "/api/find-my-phone/agent/heartbeat",
    "/api/find-my-phone/agent/location",
}


class BrowserPairingGateway(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "PenroseBrowserPairingGateway"
    sys_version = ""

    def _deny(self, status, message):
        body = json.dumps({"error": message}).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def _dispatch(self):
        parsed = urlsplit(self.path)
        route = (self.command, parsed.path)
        if parsed.query or parsed.fragment or route not in ALLOWED:
            self._deny(404, "route is not exposed by the browser-pairing gateway")
            return
        if self.headers.get("Transfer-Encoding"):
            self._deny(400, "transfer-encoded request bodies are not accepted")
            return

        body = b""
        if self.command == "POST":
            if self.headers.get_content_type() != "application/json":
                self._deny(415, "application/json is required")
                return
            try:
                length = int(self.headers.get("Content-Length", ""))
            except (TypeError, ValueError):
                self._deny(411, "a valid Content-Length is required")
                return
            if length < 1 or length > MAX_BODY_BYTES:
                self._deny(413, "request body exceeds the browser-pairing limit")
                return
            body = self.rfile.read(length)
            if len(body) != length:
                self._deny(400, "incomplete request body")
                return
            try:
                decoded = json.loads(body.decode("utf-8"))
            except (UnicodeDecodeError, json.JSONDecodeError):
                self._deny(400, "request body must be valid UTF-8 JSON")
                return
            if not isinstance(decoded, dict):
                self._deny(400, "request body must be a JSON object")
                return

        connection = http.client.HTTPConnection(
            UPSTREAM_HOST, UPSTREAM_PORT, timeout=5
        )
        try:
            headers = {}
            if body:
                headers["Content-Type"] = "application/json"
                headers["Content-Length"] = str(len(body))
            if parsed.path in AGENT_AUTH_ROUTES:
                authorization = self.headers.get("Authorization", "")
                if not authorization.startswith("Bearer ") or not 32 <= len(authorization) <= 520:
                    self._deny(401, "a valid paired-agent bearer token is required")
                    return
                headers["Authorization"] = authorization
            if parsed.path == "/api/find-my-phone/agent/pair":
                forwarded_ip = self.headers.get("CF-Connecting-IP", "").strip()
                try:
                    headers["X-Penrose-Client-IP"] = str(ipaddress.ip_address(forwarded_ip))
                except ValueError:
                    pass
            connection.request(self.command, parsed.path, body=body or None, headers=headers)
            response = connection.getresponse()
            payload = response.read(MAX_BODY_BYTES + 1)
            if len(payload) > MAX_BODY_BYTES:
                self._deny(502, "upstream response exceeded the gateway limit")
                return
            content_type = response.getheader("Content-Type", "application/json")
            self.send_response(response.status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(payload)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Connection", "close")
            self.end_headers()
            if payload:
                self.wfile.write(payload)
            self.close_connection = True
        except (OSError, http.client.HTTPException):
            self._deny(502, "local Penrose API is unavailable")
        finally:
            connection.close()

    do_GET = _dispatch
    do_POST = _dispatch
    do_PUT = _dispatch
    do_PATCH = _dispatch
    do_DELETE = _dispatch
    do_OPTIONS = _dispatch

    def log_message(self, _format, *_args):
        # Never log QR tokens or browser-submitted payloads.
        return


def main():
    server = ThreadingHTTPServer(
        (GATEWAY_HOST, GATEWAY_PORT), BrowserPairingGateway
    )
    server.daemon_threads = True
    print(
        f"Penrose browser-pairing gateway listening on "
        f"http://{GATEWAY_HOST}:{GATEWAY_PORT}; "
        f"only browser pairing and authenticated Find My Phone agent routes are exposed.",
        flush=True,
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
