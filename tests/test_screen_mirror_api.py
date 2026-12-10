"""Browser entry-point smoke test for the live screen-mirroring workspace."""
import threading
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server(
        "127.0.0.1", 0, isolated_data_dir / "screen-mirror.sqlite3"
    )
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.close()
    thread.join(timeout=2)


def test_screen_mirror_workspace_is_served_with_both_modes(api):
    request = urllib.request.Request(api + "/screen-mirror")
    with urllib.request.urlopen(request, timeout=5) as response:
        page = response.read().decode("utf-8")
    assert response.status == 200
    assert "USB cable (ADB)" in page
    assert "Wireless Debugging / Wi-Fi ADB" in page
    assert "Start screen mirroring" in page
    assert "Allow mouse and keyboard control" in page
    assert "native scrcpy window" in page
    assert "No active mirroring session" in page
