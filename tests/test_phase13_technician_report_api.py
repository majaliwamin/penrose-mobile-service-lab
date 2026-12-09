"""Phase 13 technician-report API contract tests."""

import json
import threading
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase13.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_connectivity_report_api_returns_consolidated_read_only_report(api):
    request = urllib.request.Request(
        api + "/api/connectivity/report?role=administrator",
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        assert response.status == 200
        report = json.loads(response.read().decode("utf-8"))

    assert report["report_type"] == "technician_connectivity_diagnostic"
    assert "summary" in report
    assert "findings" in report
    assert "recommendations" in report
    assert report["safety"]["read_only"] is True
    assert report["safety"]["raw_identifiers_included"] is False
    assert report["findings"][0]["code"] == "insufficient_evidence"


def test_connectivity_report_is_listed_in_api_index(api):
    request = urllib.request.Request(
        api + "/?role=administrator",
        headers={"Accept": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        payload = json.loads(response.read().decode("utf-8"))
    assert "GET /api/connectivity/report" in payload["endpoints"]
