"""Allowlist tests for the HTTPS-tunnel browser-pairing gateway."""
import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.error import HTTPError
from urllib.request import Request, urlopen

from scripts.browser_pairing_gateway import BrowserPairingGateway


def _start_gateway():
    server = ThreadingHTTPServer(("127.0.0.1", 0), BrowserPairingGateway)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread


def test_gateway_denies_every_unlisted_route_and_method():
    server, thread = _start_gateway()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/remote/status"
        try:
            urlopen(url, timeout=2)
            assert False, "unlisted route unexpectedly passed"
        except HTTPError as exc:
            assert exc.code == 404
            assert json.loads(exc.read())["error"]
        request = Request(
            f"http://127.0.0.1:{server.server_port}/mobile-connect",
            method="DELETE",
        )
        try:
            urlopen(request, timeout=2)
            assert False, "unlisted method unexpectedly passed"
        except HTTPError as exc:
            assert exc.code == 404
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_gateway_rejects_oversized_or_non_json_browser_posts():
    server, thread = _start_gateway()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/remote/browser/redeem"
        request = Request(url, data=b"not-json", headers={"Content-Type": "text/plain"})
        try:
            urlopen(request, timeout=2)
            assert False, "non-JSON request unexpectedly passed"
        except HTTPError as exc:
            assert exc.code == 415
        request = Request(
            url,
            data=b"x" * (20 * 1024),
            headers={"Content-Type": "application/json"},
        )
        try:
            urlopen(request, timeout=2)
            assert False, "oversized request unexpectedly passed"
        except HTTPError as exc:
            assert exc.code == 413
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_gateway_requires_and_forwards_bearer_only_for_find_phone_agent_routes(monkeypatch):
    captured = {}

    class UpstreamHandler(BaseHTTPRequestHandler):
        def do_POST(self):
            length = int(self.headers.get("Content-Length", "0"))
            self.rfile.read(length)
            captured["method"] = self.command
            captured["path"] = self.path
            captured["authorization"] = self.headers.get("Authorization")
            body = b'{"accepted":true}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, _format, *_args):
            return

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), UpstreamHandler)
    upstream_thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    upstream_thread.start()
    monkeypatch.setattr("scripts.browser_pairing_gateway.UPSTREAM_HOST", "127.0.0.1")
    monkeypatch.setattr(
        "scripts.browser_pairing_gateway.UPSTREAM_PORT", upstream.server_port
    )

    server, thread = _start_gateway()
    try:
        url = f"http://127.0.0.1:{server.server_port}/api/find-my-phone/agent/location"
        missing = Request(url, data=b"{}", headers={"Content-Type": "application/json"})
        try:
            urlopen(missing, timeout=2)
            assert False, "agent location request without bearer token unexpectedly passed"
        except HTTPError as exc:
            assert exc.code == 401

        token = "Bearer " + ("a" * 48)
        request = Request(
            url,
            data=b'{"latitude":-15.7,"longitude":35.0,"location_permission":true}',
            headers={"Content-Type": "application/json", "Authorization": token},
        )
        response = urlopen(request, timeout=2)
        assert json.loads(response.read()) == {"accepted": True}
        assert captured["method"] == "POST"
        assert captured["path"] == "/api/find-my-phone/agent/location"
        assert captured["authorization"] == token
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
        upstream.shutdown()
        upstream.server_close()
        upstream_thread.join(timeout=2)
