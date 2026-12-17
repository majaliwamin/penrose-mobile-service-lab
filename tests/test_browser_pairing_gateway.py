"""Allowlist tests for the HTTPS-tunnel browser-pairing gateway."""
import json
import threading
from http.server import ThreadingHTTPServer
from urllib.request import Request, urlopen
from urllib.error import HTTPError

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


def test_gateway_requires_and_forwards_bearer_only_for_find_phone_agent_routes():
    from unittest.mock import patch

    captured = {}

    class FakeResponse:
        status = 200
        def read(self, _limit):
            return b'{"accepted":true}'
        def getheader(self, _name, default=None):
            return "application/json"

    class FakeConnection:
        def __init__(self, *_args, **_kwargs):
            pass
        def request(self, method, path, body=None, headers=None):
            captured.update(method=method, path=path, body=body, headers=headers or {})
        def getresponse(self):
            return FakeResponse()
        def close(self):
            pass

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
        with patch("scripts.browser_pairing_gateway.http.client.HTTPConnection", FakeConnection):
            response = urlopen(request, timeout=2)
            assert json.loads(response.read()) == {"accepted": True}
        assert captured["method"] == "POST"
        assert captured["path"] == "/api/find-my-phone/agent/location"
        assert captured["headers"]["Authorization"] == token
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
