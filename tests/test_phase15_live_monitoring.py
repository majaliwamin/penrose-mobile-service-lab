from pathlib import Path


UI_INDEX = Path(__file__).resolve().parents[1] / "app" / "api" / "static" / "index.html"


def test_live_connectivity_monitor_is_opt_in_and_visibility_aware():
    html = UI_INDEX.read_text(encoding="utf-8")
    assert 'id="conn-live-toggle"' in html
    assert 'data-dash-permission="diagnostics.run"' in html
    assert 'id="conn-live-state"' in html
    assert 'liveEnabled: false' in html
    assert 'api("/api/connectivity/refresh"' in html
    assert "setInterval(connLivePoll, 12000)" in html
    assert 'document.addEventListener("visibilitychange"' in html
    assert 'if (document.hidden) connLiveStop()' in html
    assert 'if (name === "connectivity") {' in html
    assert 'connLiveSetEnabled(!state.connectivity.liveEnabled)' in html


def test_live_monitor_does_not_auto_pair_or_connect():
    html = UI_INDEX.read_text(encoding="utf-8")
    start = html.index("    async function connLivePoll()")
    end = html.index("    async function connAction(", start)
    monitor = html[start:end]
    assert '"/api/connectivity/refresh"' in monitor
    assert '"/api/connectivity/pair"' not in monitor
    assert '"/api/connectivity/connect"' not in monitor
    assert "adb connect" not in monitor.lower()
