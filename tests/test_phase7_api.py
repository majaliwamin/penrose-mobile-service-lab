import json
import threading
import urllib.error
import urllib.request

import pytest
from fixtures import make_zip

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "api.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}", isolated_data_dir / "api.sqlite3"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def request(base, path, payload=None, method=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method or ("POST" if data is not None else "GET"),
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def error_body(url_error):
    return json.loads(url_error.read().decode("utf-8"))


def get_text(base, path, headers=None):
    req = urllib.request.Request(base + path, headers=headers or {})
    with urllib.request.urlopen(req, timeout=5) as response:
        return response.status, response.headers.get_content_type(), response.read().decode("utf-8")


def test_health_and_index(api):
    base, _ = api
    status, body = request(base, "/health")
    assert status == 200
    assert body["status"] == "ok"

    status, body = request(base, "/")
    assert status == 200
    assert "POST /api/import" in body["endpoints"]


def test_browser_ui(api):
    base, _ = api
    status, content_type, body = get_text(base, "/", {"Accept": "text/html"})
    assert status == 200
    assert content_type == "text/html"
    assert "Penrose Firmware Workspace" in body
    assert "Import Firmware" in body

    status, content_type, body = get_text(base, "/ui", {"Accept": "application/json"})
    assert status == 200
    assert content_type == "text/html"
    assert "Firmware Inspector" in body


def test_import_list_inspect_and_compare(api, tmp_path):
    base, _ = api
    firmware = make_zip(
        tmp_path / "TECNO-CK8-Android13-GL.zip",
        {"system/build.prop": "ro.product.manufacturer: [Tecno]\nro.product.model: [CK8]\n", "boot.img": b"boot"},
    )
    status, report = request(base, "/api/import", {
        "path": str(firmware),
        "source_classification": "oem",
        "expected_sha256": None,
    })
    assert status == 201
    assert report["repository_id"] == 1
    assert report["metadata"]["manufacturer"] == "Tecno"

    status, rows = request(base, "/api/firmware?search=ck8")
    assert status == 200
    assert len(rows) == 1

    status, detail = request(base, "/api/firmware/1")
    assert status == 200
    assert detail["verification"]["signature_status"] == "unavailable"

    status, assessment = request(base, "/api/compare", {
        "package_id": 1,
        "device_report": {
            "device": {
                "serial": "TEST123", "manufacturer": "Tecno", "model": "CK8",
                "device": "ck8", "android_release": "13",
                "hardware_platform": "mt6789",
                "build_fingerprint": "TECNO/CK8/GL:13/ABC:user/release-keys",
            }
        },
    })
    assert status == 200
    assert assessment["status"] in {
        "COMPATIBLE", "POSSIBLY COMPATIBLE", "INCOMPATIBLE", "INSUFFICIENT INFORMATION"
    }

    status, events = request(base, "/api/audit")
    assert status == 200
    assert any(event["action"] == "firmware.import" for event in events)
    assert any(event["action"] == "firmware.compatibility_check" for event in events)


def test_dry_run_does_not_persist(api, tmp_path):
    base, _ = api
    firmware = make_zip(tmp_path / "firmware.zip", {"a.txt": b"x"})
    status, report = request(base, "/api/import", {"path": str(firmware), "save": False})
    assert status == 201
    assert report["repository_id"] is None

    status, rows = request(base, "/api/firmware")
    assert status == 200
    assert rows == []


def test_invalid_requests(api):
    base, _ = api
    with pytest.raises(urllib.error.HTTPError) as exc:
        request(base, "/api/unknown")
    assert exc.value.code == 404
    assert "unknown endpoint" in error_body(exc.value)["error"]

    with pytest.raises(urllib.error.HTTPError) as exc:
        request(base, "/api/import", {"path": 123})
    assert exc.value.code == 400

    req = urllib.request.Request(
        base + "/api/import", data=b"{", method="POST",
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as exc, urllib.request.urlopen(req, timeout=5) as response:
        response.read()
    assert exc.value.code == 400
    assert "valid JSON" in error_body(exc.value)["error"]


def test_split_ui_assets_are_served_from_allowlist(api):
    base, _ = api

    status, content_type, body = get_text(base, "/ui")
    assert status == 200 and content_type == "text/html"
    assert '<link rel="stylesheet" href="/static/styles.css">' in body
    assert '<script type="module" src="/static/app.js"></script>' in body
    assert "<style" not in body
    assert "<script>" not in body

    status, content_type, css = get_text(base, "/static/styles.css")
    assert status == 200
    assert content_type == "text/css"
    assert ":root" in css

    browser_modules = (
        "core.js", "dashboard.js", "connectivity.js", "quality.js",
        "security.js", "pilot.js", "diagnostics.js", "repair.js",
        "mirroring.js", "intelligence.js", "repository.js", "maintenance.js",
        "app.js",
    )
    for module in browser_modules:
        status, content_type, source = get_text(base, f"/static/{module}")
        assert status == 200, module
        assert content_type in {"text/javascript", "application/javascript"}, module
        assert source.strip(), module

    status, _, entry = get_text(base, "/static/app.js")
    assert 'from "./core.js"' in entry

    for path in ("/static/index.html", "/static/app.js/extra"):
        with pytest.raises(urllib.error.HTTPError) as denied:
            get_text(base, path)
        assert denied.value.code == 404
