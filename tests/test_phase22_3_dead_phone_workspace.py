"""Phase 22.3 dead-phone laboratory browser/API smoke tests."""

import json
import threading
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase22-3.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_dead_phone_laboratory_page_is_served(api):
    request = urllib.request.Request(api + "/dead-phone", headers={"Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=5) as response:
        page = response.read().decode("utf-8")
        assert response.status == 200
        assert "Penrose · Dead Phone Laboratory" in page
        assert "Run ADB / Fastboot / raw USB discovery" in page
        assert "/api/diagnostics/dead-phone-assessment" in page
        assert "sessionStorage" in page


def test_dead_phone_assessment_api_returns_conservative_intake(api):
    payload = {"role": "administrator", "reported_mode": "no_response"}
    request = urllib.request.Request(
        api + "/api/diagnostics/dead-phone-assessment",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert result["state"] == "awaiting_qualified_measurements"
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"
    assert result["measurements"] == []
