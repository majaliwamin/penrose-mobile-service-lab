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
            data=b"{}",
            headers={"Content-Type": "application/json", "Content-Length": str(20 * 1024)},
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
