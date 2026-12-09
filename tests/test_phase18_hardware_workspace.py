"""Phase 18 interactive hardware workspace API and UI tests."""
import json
import threading
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase18.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_hardware_catalogue_api_returns_validated_empty_catalogue(api):
    request = urllib.request.Request(
        api + "/api/hardware/catalogue?role=administrator",
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        payload = json.loads(response.read().decode("utf-8"))

    assert payload["schema_version"] == 1
    assert payload["boards"] == []
    assert payload["components"] == []
    assert payload["viewer_capabilities"]["zoom"] is True
    assert payload["viewer_capabilities"]["pan"] is True
    assert payload["safety"]["exact_board_revision_required"] is True
    assert payload["safety"]["generated_images"] is False


def test_hardware_workspace_is_served_and_contains_interactive_controls(api):
    with urllib.request.urlopen(api + "/hardware", timeout=5) as response:
        html = response.read().decode("utf-8")
    assert "Penrose Hardware Intelligence" in html
    assert 'id="plus"' in html
    assert 'id="minus"' in html
    assert 'id="stage"' in html
    assert "penrose_session_token" in html
    assert "Verified board image unavailable" in html



def test_hardware_workspace_displays_live_device_identity_evidence_panel(api):
    with urllib.request.urlopen(api + "/hardware", timeout=5) as response:
        html = response.read().decode("utf-8")
    assert 'id="deviceEvidence"' in html
    assert 'api("/api/connectivity/devices")' in html
    assert "hardware_revision" in html
    assert "Not independently detected" in html
    assert "Boot revision hints are not treated as physical PCB revision." in html
