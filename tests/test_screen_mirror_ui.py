"""UI and API regression checks for screen mirroring."""
# ruff: noqa: I001

import pathlib


UI_INDEX = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "static" / "index.html"
API_SERVER = pathlib.Path(__file__).resolve().parents[1] / "app" / "api" / "server.py"


def test_mirroring_ui_defaults_to_view_only_and_requires_explicit_control_opt_in():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert 'id="conn-mirror-control" type="checkbox"' in html
    assert "Start screen mirror" in html
    assert "Stop screen mirror" in html
    assert "window.confirm(" in html
    assert "allow_control: allowControl" in html
    assert "native scrcpy window" in html.lower()


def test_mirroring_ui_only_offers_connected_adb_targets():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert '["usb_adb", "wifi_adb"].includes(device.transport)' in html
    assert 'device.target && ["authorized", "connected"].includes(device.connection_state)' in html


def test_mirroring_api_is_authenticated_and_control_requires_diagnostics_permission():
    source = API_SERVER.read_text(encoding="utf-8")
    assert '"/api/connectivity/mirror/start": "connect"' in source
    assert '"/api/connectivity/mirror/stop": "connect"' in source
    assert 'self._identity(body=body, permission="diagnostics.run")' in source
    assert 'self.screen_mirror.start(' in source
    assert 'self.screen_mirror.stop(' in source
