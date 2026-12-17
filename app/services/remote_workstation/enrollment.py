"""Short-lived, single-use QR enrollment attempts for remote workstation sessions.

This module creates enrollment credentials only. A successful redemption is
NOT treated as a connected device; the transport handshake must still verify
the agent before the workstation may mark a device connected.
"""
from __future__ import annotations

import base64
import io
import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from urllib.parse import urlencode


class EnrollmentError(ValueError):
    pass


_FINGERPRINT_CHARS = set("0123456789abcdef")
_LINK_KEYS = (
    "attempt_id", "session_id", "endpoint", "token", "stream_host",
    "stream_port", "tls_fingerprint",
)


def _normalise_fingerprint(value) -> str:
    text = str(value or "").strip().lower()
    if len(text) != 64 or any(ch not in _FINGERPRINT_CHARS for ch in text):
        raise EnrollmentError(
            "a SHA-256 TLS certificate fingerprint is required for LAN enrollment"
        )
    return text


@dataclass
class EnrollmentAttempt:
    attempt_id: str
    session_id: str
    actor: str
    token_digest: str
    session_token: str
    stream_host: str
    stream_port: int
    tls_fingerprint: str
    created: float
    expires: float
    state: str = "waiting"


class QREnrollmentManager:
    """In-memory enrollment attempts; secrets are stored only as SHA-256 digests."""

    def __init__(self, *, ttl_seconds: int = 180, clock=time.monotonic):
        self.ttl_seconds = max(120, min(int(ttl_seconds), 300))
        self._clock = clock
        self._attempts: dict[str, EnrollmentAttempt] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _digest(token: str) -> str:
        import hashlib
        return hashlib.sha256(token.encode("utf-8")).hexdigest()

    def create(self, *, session_id: str, actor: str, endpoint: str,
               session_token: str, stream_host: str, stream_port: int,
               tls_fingerprint: str) -> dict:
        if not session_id or not actor or not endpoint.startswith(("http://", "https://")):
            raise EnrollmentError("session, actor and an HTTP(S) endpoint are required")
        fingerprint = _normalise_fingerprint(tls_fingerprint)
        now = self._clock()
        token = secrets.token_urlsafe(32)
        attempt_id = str(uuid.uuid4())
        attempt = EnrollmentAttempt(
            attempt_id=attempt_id,
            session_id=str(session_id),
            actor=str(actor),
            token_digest=self._digest(token),
            session_token=str(session_token),
            stream_host=str(stream_host),
            stream_port=int(stream_port),
            tls_fingerprint=fingerprint,
            created=now,
            expires=now + self.ttl_seconds,
        )
        with self._lock:
            for old in self._attempts.values():
                if old.session_id == str(session_id) and old.state == "waiting":
                    old.state = "superseded"
            self._attempts[attempt_id] = attempt
        payload = {
            "version": 1,
            "type": "penrose-workstation-enrollment",
            "attempt_id": attempt_id,
            "session_id": str(session_id),
            "endpoint": endpoint.rstrip("/"),
            "token": token,
            "stream_host": str(stream_host),
            "stream_port": int(stream_port),
            "tls_fingerprint": fingerprint,
            "expires_in": self.ttl_seconds,
        }
        return {
            "attempt_id": attempt_id,
            "session_id": str(session_id),
            "state": "waiting",
            "expires_in": self.ttl_seconds,
            "payload": payload,
            "deep_link": "penrose://enroll?" + urlencode({key: payload[key] for key in _LINK_KEYS}),
            "qr_data_url": self._qr_data_url(payload),
        }

    @staticmethod
    def _qr_data_url(payload: dict) -> str:
        try:
            import qrcode
        except ImportError as exc:
            raise EnrollmentError("QR support is unavailable; install the project dependencies") from exc
        link = "penrose://enroll?" + urlencode({key: payload[key] for key in _LINK_KEYS})
        image = qrcode.make(link)
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
        return "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")

    def status(self, attempt_id: str, *, session_id: str) -> dict:
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None or attempt.session_id != str(session_id):
                raise EnrollmentError("enrollment attempt was not found")
            self._expire(attempt)
            return {
                "attempt_id": attempt.attempt_id,
                "session_id": attempt.session_id,
                "state": attempt.state,
                "expires_in": max(0, int(attempt.expires - self._clock())),
            }

    def redeem(self, *, attempt_id: str, token: str, session_id: str) -> dict:
        if not isinstance(token, str) or len(token) < 32:
            raise EnrollmentError("invalid enrollment token")
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None or attempt.session_id != str(session_id):
                raise EnrollmentError("enrollment attempt was not found")
            self._expire(attempt)
            if attempt.state != "waiting":
                raise EnrollmentError("enrollment attempt is no longer usable")
            import hmac
            if not hmac.compare_digest(attempt.token_digest, self._digest(token)):
                raise EnrollmentError("invalid enrollment token")
            attempt.state = "redeemed"
            return {
                "attempt_id": attempt.attempt_id,
                "session_id": attempt.session_id,
                "state": "redeemed",
                "stream_host": attempt.stream_host,
                "stream_port": attempt.stream_port,
                "tls_fingerprint": attempt.tls_fingerprint,
                "session_token": attempt.session_token,
            }

    def mark_connected(self, session_id: str) -> None:
        """Advance a redeemed attempt only after the stream handshake succeeds."""
        with self._lock:
            for attempt in self._attempts.values():
                if attempt.session_id == str(session_id) and attempt.state == "redeemed":
                    attempt.state = "connected"

    def invalidate_session(self, session_id: str) -> None:
        """Cancel every unused attempt when the workstation session ends."""
        with self._lock:
            for attempt in self._attempts.values():
                if attempt.session_id == str(session_id) and attempt.state in {"waiting", "redeemed"}:
                    attempt.state = "cancelled"

    def cancel(self, attempt_id: str, *, session_id: str) -> dict:
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None or attempt.session_id != str(session_id):
                raise EnrollmentError("enrollment attempt was not found")
            if attempt.state == "waiting":
                attempt.state = "cancelled"
            return {"attempt_id": attempt.attempt_id, "state": attempt.state}

    def _expire(self, attempt: EnrollmentAttempt) -> None:
        if attempt.state == "waiting" and self._clock() >= attempt.expires:
            attempt.state = "expired"



@dataclass
class BrowserPairingAttempt:
    attempt_id: str
    session_id: str
    token_digest: str
    created: float
    expires: float
    state: str = "waiting"
    browser_token_digest: str = ""
    profile: dict | None = None


class BrowserPairingManager:
    """Short-lived browser-only pairing; never returns Android-agent stream secrets."""

    def __init__(self, *, ttl_seconds: int = 180, clock=time.monotonic):
        self.ttl_seconds = max(60, min(int(ttl_seconds), 300))
        self._clock = clock
        self._attempts: dict[str, BrowserPairingAttempt] = {}
        self._lock = threading.RLock()

    @staticmethod
    def _digest(value: str) -> str:
        import hashlib
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    def create(self, *, session_id: str, endpoint: str) -> dict:
        from urllib.parse import urlencode
        if not session_id or not endpoint.startswith("https://"):
            raise EnrollmentError("browser pairing requires a session and HTTPS endpoint")
        token = secrets.token_urlsafe(32)
        attempt_id = str(uuid.uuid4())
        now = self._clock()
        attempt = BrowserPairingAttempt(
            attempt_id=attempt_id,
            session_id=str(session_id),
            token_digest=self._digest(token),
            created=now,
            expires=now + self.ttl_seconds,
        )
        with self._lock:
            for old in self._attempts.values():
                if old.session_id == str(session_id) and old.state == "waiting":
                    old.state = "superseded"
            self._attempts[attempt_id] = attempt
        query = urlencode({"attempt_id": attempt_id, "token": token})
        url = endpoint.rstrip("/") + "/mobile-connect#" + query
        try:
            import io

            import qrcode
            image = qrcode.make(url)
            buffer = io.BytesIO()
            image.save(buffer, format="PNG")
            qr_data_url = "data:image/png;base64," + base64.b64encode(buffer.getvalue()).decode("ascii")
        except ImportError as exc:
            raise EnrollmentError("QR support is unavailable") from exc
        return {
            "attempt_id": attempt_id,
            "session_id": str(session_id),
            "state": "waiting",
            "expires_in": self.ttl_seconds,
            "browser_url": url,
            "qr_data_url": qr_data_url,
        }

    def redeem(self, *, attempt_id: str, token: str) -> dict:
        if not isinstance(token, str) or len(token) < 32:
            raise EnrollmentError("invalid browser pairing token")
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None:
                raise EnrollmentError("browser pairing attempt was not found")
            self._expire(attempt)
            if attempt.state != "waiting":
                raise EnrollmentError("browser pairing link is expired or already used")
            import hmac
            if not hmac.compare_digest(attempt.token_digest, self._digest(token)):
                raise EnrollmentError("invalid browser pairing token")
            browser_token = secrets.token_urlsafe(32)
            attempt.browser_token_digest = self._digest(browser_token)
            attempt.state = "paired"
            return {
                "attempt_id": attempt.attempt_id,
                "session_id": attempt.session_id,
                "state": "paired",
                "browser_token": browser_token,
            }

    def report(self, *, attempt_id: str, browser_token: str, profile: dict) -> dict:
        if not isinstance(profile, dict):
            raise EnrollmentError("browser profile must be an object")
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None:
                raise EnrollmentError("browser pairing attempt was not found")
            self._expire(attempt)
            import hmac
            if attempt.state != "paired" or not hmac.compare_digest(
                attempt.browser_token_digest, self._digest(str(browser_token or ""))
            ):
                raise EnrollmentError("browser session is not authorized")
            safe = {
                "user_agent": str(profile.get("user_agent") or "")[:300],
                "platform": str(profile.get("platform") or "")[:80],
                "language": str(profile.get("language") or "")[:35],
                "screen_width": self._bounded_int(profile.get("screen_width"), 1, 10000),
                "screen_height": self._bounded_int(profile.get("screen_height"), 1, 10000),
                "timezone": str(profile.get("timezone") or "")[:80],
                "device_memory_gb": self._bounded_number(profile.get("device_memory_gb"), 0, 128),
                "hardware_concurrency": self._bounded_int(profile.get("hardware_concurrency"), 1, 256),
                "touch_points": self._bounded_int(profile.get("touch_points"), 0, 100),
            }
            attempt.profile = safe
            return {"attempt_id": attempt.attempt_id, "state": attempt.state, "profile": safe}

    @staticmethod
    def _bounded_int(value, minimum, maximum):
        try:
            number = int(value)
        except (TypeError, ValueError):
            return None
        return number if minimum <= number <= maximum else None

    @staticmethod
    def _bounded_number(value, minimum, maximum):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        return number if minimum <= number <= maximum else None

    def status(self, attempt_id: str, *, session_id: str) -> dict:
        with self._lock:
            attempt = self._attempts.get(str(attempt_id))
            if attempt is None or attempt.session_id != str(session_id):
                raise EnrollmentError("browser pairing attempt was not found")
            self._expire(attempt)
            return {
                "attempt_id": attempt.attempt_id,
                "session_id": attempt.session_id,
                "state": attempt.state,
                "expires_in": max(0, int(attempt.expires - self._clock())),
                "profile": attempt.profile,
            }

    def invalidate_session(self, session_id: str) -> None:
        """Revoke pending and paired browser credentials when a workstation ends."""
        with self._lock:
            for attempt in self._attempts.values():
                if attempt.session_id == str(session_id) and attempt.state in {"waiting", "paired"}:
                    attempt.state = "cancelled"
                    attempt.browser_token_digest = ""

    def _expire(self, attempt):
        if attempt.state in {"waiting", "paired"} and self._clock() >= attempt.expires:
            attempt.state = "expired"
