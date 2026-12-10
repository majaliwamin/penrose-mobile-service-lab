"""Penrose-owned mirroring session orchestration.

This layer owns consent, device authorization, session lifecycle and remote
gateway hand-off. It deliberately does not launch an external scrcpy process
or claim that a video stream exists before the native gateway is connected.
"""

from __future__ import annotations

import hashlib
import secrets
import threading
import time
import uuid
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from typing import ClassVar


class NativeMirroringError(ValueError):
    """A mirroring session cannot safely be created or changed."""


@dataclass
class NativeMirrorSession:
    session_id: str
    device_id: str
    transport: str
    state: str
    created_at: str
    updated_at: str
    expires_at_epoch: float
    consent_recorded: bool
    control_enabled: bool
    stream_state: str
    gateway_id: str | None = None
    remote_viewers: int = 0
    token_digest: str = ""

    def public_dict(self):
        data = asdict(self)
        data.pop("token_digest", None)
        data.pop("expires_at_epoch", None)
        data["remote_viewers"] = int(self.remote_viewers)
        return data


class NativeMirroringService:
    """Manage one short-lived, consent-bound Penrose mirror session.

    Video transport is provided by a future Penrose Device Engine gateway.
    Session creation never fabricates a frame and never starts a host process.
    """

    ALLOWED_STATES: ClassVar[frozenset[str]] = frozenset(\n        {"created", "gateway_connected", "streaming", "stopped", "expired"}\n    )

    def __init__(self, connectivity, *, clock=None, ttl_seconds=900):
        self.connectivity = connectivity
        self._clock = clock or time.time
        self.ttl_seconds = max(60, min(int(ttl_seconds), 3600))
        self._lock = threading.RLock()
        self._session: NativeMirrorSession | None = None

    @staticmethod
    def _identity(identity):
        identity = identity or {}
        return {
            "actor": str(identity.get("actor") or "local-user"),
            "role": str(identity.get("role") or "technician"),
        }

    def _require_permission(self, identity):
        self.connectivity.require_view(identity)
        resolved = self._identity(identity)
        self.connectivity.rbac.require(resolved["role"], "diagnostics.run")
        return resolved

    def _resolve_endpoint(self, *, serial, transport):
        if transport not in {"usb_adb", "wifi_adb"}:
            raise NativeMirroringError("Only USB ADB and paired wireless ADB are supported.")
        if not isinstance(serial, str) or not serial.strip() or len(serial) > 256:
            raise NativeMirroringError("Choose a device from the latest Penrose discovery list.")
        endpoint = self.connectivity.endpoints.get((transport, serial))
        if endpoint is None:
            raise NativeMirroringError("The selected device is not in the latest discovery inventory.")
        if endpoint.connection_state not in {"authorized", "connected", "device"}:
            raise NativeMirroringError("The device has not authorised this Penrose host for ADB.")
        try:
            observed = datetime.fromisoformat(endpoint.last_seen)
            if observed.tzinfo is None:
                observed = observed.replace(tzinfo=UTC)
            age = self._clock() - observed.timestamp()
        except (TypeError, ValueError, OverflowError):
            raise NativeMirroringError("The device discovery timestamp is invalid.") from None
        if age < -30 or age > 90:
            raise NativeMirroringError("Device discovery is stale; refresh Penrose connectivity first.")
        return endpoint

    def _expire_if_needed(self):
        session = self._session
        if session and session.state not in {"stopped", "expired"} and self._clock() >= session.expires_at_epoch:
            session.state = "expired"
            session.stream_state = "closed"
            session.updated_at = datetime.now(UTC).isoformat()

    def start(self, identity, *, serial, transport, customer_consent, allow_control=False):
        resolved = self._require_permission(identity)
        if customer_consent is not True:
            raise NativeMirroringError("Customer consent must be explicitly recorded before mirroring.")
        if not isinstance(allow_control, bool):
            raise NativeMirroringError("allow_control must be a boolean.")
        endpoint = self._resolve_endpoint(serial=serial, transport=transport)
        now = self._clock()
        with self._lock:
            self._expire_if_needed()
            if self._session and self._session.state not in {"stopped", "expired"}:
                raise NativeMirroringError("A Penrose mirroring session is already active.")
            token = secrets.token_urlsafe(32)
            self._session = NativeMirrorSession(
                session_id=str(uuid.uuid4()),
                device_id=endpoint.device_id,
                transport=transport,
                state="created",
                created_at=datetime.now(UTC).isoformat(),
                updated_at=datetime.now(UTC).isoformat(),
                expires_at_epoch=now + self.ttl_seconds,
                consent_recorded=True,
                control_enabled=allow_control,
                stream_state="waiting_for_penrose_gateway",
                token_digest=hashlib.sha256(token.encode("utf-8")).hexdigest(),
            )
            self.connectivity._record(
                "native_mirror_session_create",
                resolved,
                "created",
                target_id=endpoint.device_id,
                transport=transport,
                customer_consent=True,
                control_enabled=allow_control,
                session_id=self._session.session_id,
            )
            # The bearer token is returned once. Persist only its digest.
            return {
                **self._session.public_dict(),
                "gateway_token": token,
                "video_available": False,
                "message": "Session created. Waiting for a paired Penrose Device Engine; no video is available yet.",
            }

    def attach_gateway(self, identity, *, session_id, gateway_id, token):
        resolved = self._require_permission(identity)
        if not isinstance(gateway_id, str) or not gateway_id.strip() or len(gateway_id) > 128:
            raise NativeMirroringError("A valid paired gateway identifier is required.")
        if not isinstance(token, str) or len(token) < 32 or len(token) > 256:
            raise NativeMirroringError("A valid one-time gateway token is required.")
        with self._lock:
            self._expire_if_needed()
            session = self._session
            if not session or session.session_id != session_id or session.state in {"stopped", "expired"}:
                raise NativeMirroringError("The mirroring session is unavailable or expired.")
            digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
            if not secrets.compare_digest(digest, session.token_digest):
                raise NativeMirroringError("Gateway authentication failed.")
            if session.gateway_id is not None:
                raise NativeMirroringError("A gateway is already attached to this session.")
            session.gateway_id = gateway_id
            session.state = "gateway_connected"
            session.stream_state = "negotiating"
            session.updated_at = datetime.now(UTC).isoformat()
            # One-time bearer credential: invalidate it after successful use.
            session.token_digest = ""
            self.connectivity._record(
                "native_mirror_gateway_attach",
                resolved,
                "connected",
                target_id=session.device_id,
                session_id=session.session_id,
            )
            return {**session.public_dict(), "video_available": False}

    def mark_streaming(self, identity, *, session_id, gateway_id):
        resolved = self._require_permission(identity)
        with self._lock:
            self._expire_if_needed()
            session = self._session
            if not session or session.session_id != session_id or session.state != "gateway_connected":
                raise NativeMirroringError("A gateway-authenticated session is required before streaming.")
            if session.gateway_id != gateway_id:
                raise NativeMirroringError("The gateway does not own this mirroring session.")
            session.state = "streaming"
            session.stream_state = "live"
            session.updated_at = datetime.now(UTC).isoformat()
            self.connectivity._record(
                "native_mirror_stream_start",
                resolved,
                "streaming",
                target_id=session.device_id,
                session_id=session.session_id,
            )
            return {**session.public_dict(), "video_available": True}

    def status(self, identity):
        self._require_permission(identity)
        with self._lock:
            self._expire_if_needed()
            if not self._session:
                return {"status": "stopped", "video_available": False}
            return {
                **self._session.public_dict(),
                "video_available": self._session.state == "streaming",
            }

    def stop(self, identity, *, session_id):
        resolved = self._require_permission(identity)
        with self._lock:
            session = self._session
            if not session or session.session_id != session_id:
                raise NativeMirroringError("The requested mirroring session was not found.")
            if session.state not in {"stopped", "expired"}:
                session.state = "stopped"
                session.stream_state = "closed"
                session.token_digest = ""
                session.gateway_id = None
                session.remote_viewers = 0
                session.updated_at = datetime.now(UTC).isoformat()
                self.connectivity._record(
                    "native_mirror_session_stop",
                    resolved,
                    "stopped",
                    target_id=session.device_id,
                    session_id=session.session_id,
                )
            return {**session.public_dict(), "video_available": False}


__all__ = ["NativeMirrorSession", "NativeMirroringError", "NativeMirroringService"]
