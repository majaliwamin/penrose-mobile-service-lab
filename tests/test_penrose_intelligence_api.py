"""HTTP smoke tests for the Penrose Intelligence API."""
import json
import threading
import urllib.error
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def intelligence_api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "intelligence.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def post(base, path, payload):
    request = urllib.request.Request(
        base + path,
        data=json.dumps(payload).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        return response.status, json.loads(response.read().decode("utf-8"))


def test_intelligence_status_and_local_chat(intelligence_api):
    request = urllib.request.Request(intelligence_api + "/api/intelligence/status")
    with urllib.request.urlopen(request, timeout=5) as response:
        status = json.loads(response.read().decode("utf-8"))

    assert status["assistant"] == "Penrose Intelligence"
    assert status["local_specialists"] == 4
    assert status["execution"] == "analysis_only"

    code, result = post(intelligence_api, "/api/intelligence/chat", {
        "message": "My phone is not detected over Wi-Fi ADB",
    })
    assert code == 200
    assert result["assistant"] == "Penrose Intelligence"
    assert result["provider"] == "local"
    assert result["execution"] == "analysis_only"
    assert "connectivity-specialist" in result["specialists"]
    assert "unauthorized" in result["answer"].lower() or "authorisation" in result["answer"].lower()


def test_intelligence_rejects_empty_message(intelligence_api):
    request = urllib.request.Request(
        intelligence_api + "/api/intelligence/chat",
        data=b'{"message":""}',
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with pytest.raises(urllib.error.HTTPError) as error:
        urllib.request.urlopen(request, timeout=5)
    assert error.value.code == 400
