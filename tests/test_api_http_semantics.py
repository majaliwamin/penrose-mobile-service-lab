"""HTTP method semantics and error-body hygiene for the composed handler."""

import json
import socket
import threading
import urllib.error
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "api.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", server
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def raw_request(base, method, path):
    """Send one request on a fresh socket and return the raw response bytes."""
    host, port = base.replace("http://", "").split(":")
    request = (
        f"{method} {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n"
    ).encode("ascii")
    with socket.create_connection((host, int(port)), timeout=5) as connection:
        connection.sendall(request)
        chunks = []
        while True:
            data = connection.recv(4096)
            if not data:
                break
            chunks.append(data)
    return b"".join(chunks)


def split_response(raw):
    head, _, body = raw.partition(b"\r\n\r\n")
    return head.decode("iso-8859-1"), body


def test_head_sends_get_headers_but_no_body(api):
    base, _ = api
    head, body = split_response(raw_request(base, "HEAD", "/health"))

    assert head.startswith("HTTP/1.1 200")
    assert "Content-Type: application/json" in head
    assert "Content-Length: " in head
    assert body == b""


def test_head_on_static_asset_sends_no_body(api):
    base, _ = api
    head, body = split_response(raw_request(base, "HEAD", "/static/styles.css"))

    assert head.startswith("HTTP/1.1 200")
    assert "Content-Type: text/css" in head
    assert int(_header(head, "Content-Length")) > 0
    assert body == b""


def test_options_advertises_supported_methods(api):
    base, _ = api
    head, body = split_response(raw_request(base, "OPTIONS", "/health"))

    assert head.startswith("HTTP/1.1 204")
    allowed = {part.strip() for part in _header(head, "Allow").split(",")}
    assert {"GET", "HEAD", "POST", "OPTIONS"} <= allowed
    assert body == b""


def test_unhandled_failure_hides_exception_details(api, monkeypatch):
    base, server = api

    def explode():
        raise RuntimeError("secret token=abc123")

    monkeypatch.setattr(server.workspace, "overview", explode)

    with pytest.raises(urllib.error.HTTPError) as captured:
        urllib.request.urlopen(base + "/api/overview", timeout=5)

    error = captured.value
    payload = json.loads(error.read().decode("utf-8"))
    assert error.code == 500
    assert payload["error"] == "internal server error"
    assert "secret token" not in json.dumps(payload)
    assert payload.get("request_id")


def _header(head, name):
    prefix = name.lower() + ":"
    for line in head.splitlines():
        if line.lower().startswith(prefix):
            return line.split(":", 1)[1].strip()
    raise AssertionError(f"missing {name} header in {head!r}")
