"""Tests for short-lived QR enrollment attempts."""
import base64

import pytest

from app.services.remote_workstation.enrollment import (
    EnrollmentError,
    QREnrollmentManager,
)

TLS_PIN = "ab" * 32


def test_create_returns_scannable_png_and_never_exposes_digest():
    manager = QREnrollmentManager()
    result = manager.create(
        session_id="session-123", actor="tech-1", endpoint="http://192.168.1.20:8765",
        session_token="session-secret-token", stream_host="192.168.1.20",
        stream_port=43210, tls_fingerprint=TLS_PIN,
    )
    assert result["state"] == "waiting"
    assert result["expires_in"] == 180
    assert result["payload"]["type"] == "penrose-workstation-enrollment"
    assert result["deep_link"].startswith("penrose://enroll?")
    assert result["payload"]["session_id"] == "session-123"
    png = base64.b64decode(result["qr_data_url"].split(",", 1)[1])
    assert png.startswith(b"\x89PNG\r\n\x1a\n")
    assert "token_digest" not in result
    assert len(result["payload"]["token"]) >= 32
    assert "stream_host=192.168.1.20" in result["deep_link"]
    assert "stream_port=43210" in result["deep_link"]
    assert "tls_fingerprint=" + TLS_PIN in result["deep_link"]
    assert result["payload"]["tls_fingerprint"] == TLS_PIN


def test_valid_redeem_is_single_use_and_session_bound():
    manager = QREnrollmentManager()
    created = manager.create(
        session_id="s1", actor="tech-1", endpoint="http://192.168.1.20:8765",
        session_token="session-secret-token", stream_host="192.168.1.20",
        stream_port=43210, tls_fingerprint=TLS_PIN,
    )
    payload = created["payload"]
    with pytest.raises(EnrollmentError):
        manager.redeem(
            attempt_id=payload["attempt_id"], token=payload["token"], session_id="other"
        )
    redeemed = manager.redeem(
        attempt_id=payload["attempt_id"], token=payload["token"], session_id="s1"
    )
    assert redeemed["state"] == "redeemed"
    assert redeemed["stream_host"] == "192.168.1.20"
    assert redeemed["stream_port"] == 43210
    assert redeemed["tls_fingerprint"] == TLS_PIN
    assert redeemed["session_token"] == "session-secret-token"
    assert manager.status(payload["attempt_id"], session_id="s1")["state"] == "redeemed"
    manager.mark_connected("s1")
    assert manager.status(payload["attempt_id"], session_id="s1")["state"] == "connected"
    with pytest.raises(EnrollmentError):
        manager.redeem(
            attempt_id=payload["attempt_id"], token=payload["token"], session_id="s1"
        )


def test_invalid_token_cancel_and_regenerate_invalidate_old_attempt():
    manager = QREnrollmentManager()
    first = manager.create(session_id="s1", actor="tech-1", endpoint="http://host:8765", session_token="session-secret-token", stream_host="192.168.1.20", stream_port=43210, tls_fingerprint=TLS_PIN)
    with pytest.raises(EnrollmentError):
        manager.redeem(
            attempt_id=first["attempt_id"], token="x" * 40, session_id="s1"
        )
    second = manager.create(session_id="s1", actor="tech-1", endpoint="http://host:8765", session_token="session-secret-token", stream_host="192.168.1.20", stream_port=43210, tls_fingerprint=TLS_PIN)
    assert manager.status(first["attempt_id"], session_id="s1")["state"] == "superseded"
    assert manager.cancel(second["attempt_id"], session_id="s1")["state"] == "cancelled"


def test_attempt_expires():
    now = [100.0]
    manager = QREnrollmentManager(clock=lambda: now[0])
    created = manager.create(session_id="s1", actor="tech-1", endpoint="http://host:8765", session_token="session-secret-token", stream_host="192.168.1.20", stream_port=43210, tls_fingerprint=TLS_PIN)
    now[0] += 181
    assert manager.status(created["attempt_id"], session_id="s1")["state"] == "expired"
    with pytest.raises(EnrollmentError):
        manager.redeem(
            attempt_id=created["attempt_id"],
            token=created["payload"]["token"],
            session_id="s1",
        )


def test_enrollment_requires_a_sha256_tls_fingerprint():
    manager = QREnrollmentManager()
    for bad in (None, "", "xyz", "ab" * 31, "zz" * 32, "AB" * 32 + "0"):
        with pytest.raises(EnrollmentError):
            manager.create(
                session_id="s1", actor="tech-1", endpoint="http://host:8765",
                session_token="session-secret-token", stream_host="192.168.1.20",
                stream_port=43210, tls_fingerprint=bad,
            )
