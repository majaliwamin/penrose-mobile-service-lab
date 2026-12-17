"""Security and lifecycle tests for browser-only QR pairing."""
import pytest

from app.services.remote_workstation.enrollment import (
    BrowserPairingManager,
    EnrollmentError,
)


def test_browser_pairing_is_https_single_use_and_separate_from_agent_tokens():
    manager = BrowserPairingManager()
    enrollment = manager.create(
        session_id="rs-browser-test",
        endpoint="https://penrose.example",
    )
    assert enrollment["browser_url"].startswith("https://penrose.example/mobile-connect#")
    assert enrollment["qr_data_url"].startswith("data:image/png;base64,")
    assert "stream_token" not in enrollment
    from urllib.parse import parse_qs, urlsplit
    query = parse_qs(urlsplit(enrollment["browser_url"]).fragment)
    paired = manager.redeem(attempt_id=enrollment["attempt_id"], token=query["token"][0])
    assert paired["state"] == "paired"
    assert "session_token" not in paired
    with pytest.raises(EnrollmentError):
        manager.redeem(attempt_id=enrollment["attempt_id"], token=query["token"][0])


def test_browser_pairing_requires_https():
    manager = BrowserPairingManager()
    with pytest.raises(EnrollmentError):
        manager.create(session_id="rs-http", endpoint="http://192.168.1.50:8765")


def test_browser_profile_requires_pairing_and_is_bounded():
    manager = BrowserPairingManager()
    enrollment = manager.create(session_id="rs-profile", endpoint="https://penrose.example")
    from urllib.parse import parse_qs, urlsplit
    query = parse_qs(urlsplit(enrollment["browser_url"]).fragment)
    attempt_id, token = enrollment["attempt_id"], query["token"][0]
    paired = manager.redeem(attempt_id=attempt_id, token=token)
    profile = manager.report(
        attempt_id=attempt_id,
        browser_token=paired["browser_token"],
        profile={
            "user_agent": "A" * 500,
            "platform": "Android",
            "screen_width": 412,
            "screen_height": 915,
            "hardware_concurrency": 9999,
            "touch_points": 10,
        },
    )
    assert profile["profile"]["user_agent"] == "A" * 300
    assert profile["profile"]["screen_width"] == 412
    assert profile["profile"]["hardware_concurrency"] is None
    assert profile["profile"]["touch_points"] == 10
    with pytest.raises(EnrollmentError):
        manager.report(
            attempt_id=attempt_id,
            browser_token="wrong-token",
            profile={"platform": "Android"},
        )


def test_browser_pairing_attempt_expires():
    now = [100.0]
    manager = BrowserPairingManager(clock=lambda: now[0])
    enrollment = manager.create(session_id="rs-expire", endpoint="https://penrose.example")
    from urllib.parse import parse_qs, urlsplit
    token = parse_qs(urlsplit(enrollment["browser_url"]).fragment)["token"][0]
    now[0] += 301
    with pytest.raises(EnrollmentError):
        manager.redeem(attempt_id=enrollment["attempt_id"], token=token)



def test_stopping_session_revokes_waiting_and_paired_browser_credentials():
    manager = BrowserPairingManager()
    waiting = manager.create(session_id="rs-stop", endpoint="https://penrose.example")
    paired = manager.create(session_id="rs-stop-2", endpoint="https://penrose.example")
    from urllib.parse import parse_qs, urlsplit
    token = parse_qs(urlsplit(paired["browser_url"]).fragment)["token"][0]
    manager.redeem(attempt_id=paired["attempt_id"], token=token)
    manager.invalidate_session("rs-stop")
    manager.invalidate_session("rs-stop-2")
    assert manager.status(waiting["attempt_id"], session_id="rs-stop")["state"] == "cancelled"
    assert manager.status(paired["attempt_id"], session_id="rs-stop-2")["state"] == "cancelled"
