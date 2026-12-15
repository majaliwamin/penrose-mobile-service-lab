""""Phase 19 HTTP route and workspace integration tests."""
import json
import threading
import urllib.error
import urllib.request

from app.api.server import build_server


def test_board_image_route_fails_closed_without_active_session(isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase19.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        url = (
            f"http://127.0.0.1:{server.server_address[1]}"
            "/api/hardware/board-image?role=administrator&board_id=unknown&side=front"
        )
        try:
            urllib.request.urlopen(url, timeout=5)
        except urllib.error.HTTPError as error:
            # Board images now require an active authenticated workstation session.
            # With no session, the route deliberately hides the resource (404).
            assert error.code == 404
            payload = json.loads(error.read().decode("utf-8"))
            assert payload.get("error")
        else:
            raise AssertionError("A board image must not be served without an active session.")
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_hardware_workspace_includes_verified_image_delivery_controls():
    from pathlib import Path

    html = (Path(__file__).parents[1] / "app" / "api" / "static" / "hardware.html").read_text(
        encoding="utf-8"
    )
    assert "/api/hardware/board-image" in html
    assert "loadBoardImage" in html
    assert "encodeURIComponent(board)" in html
    assert "encodeURIComponent(side)" in html
"