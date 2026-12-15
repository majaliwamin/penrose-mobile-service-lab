"""QR connection-attempts for the Phase 24 remote workstation.

A QR attempt is a short-lived, one-time bridge between a handset scanning a
code rendered by the workstation and the existing ADB / remote-session connect
path. The QR payload carries only an opaque attempt id and a one-time token;
no durable credential, no session token and no device secret is embedded.

The server never marks an attempt connected until an ADB device is actually
identified/authorized and a real remote workstation session is opened through
the existing session service.
"""

from __future__ import annotations

import secrets
import threading
import time
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

VIEW_PERMISSION = "diagnostics.view"
CONTROL_PERMISSION = "diagnostics.run"
# connectivity service actions
VIEW_ACTION = "view"
CONTROL_ACTION = "connect"

ATTEMPT_TTL_SECONDS = 180  # 3 minutes (within requested 2-5 min)
TOKEN_BYTES = 32


class QRAttemptError(ValueError):
    """A QR connection attempt cannot be completed safely."""


class QRAttemptNotFound(QRAttemptError):
    """The attempt is not known."""


class QRAttemptRejected(QRAttemptError):
    """The attempt cannot be redeemed in its current state."""


def _iso_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def _new_id() -> str:
    return "qr-" + uuid.uuid4().hex[:16]


def _new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def _mask_ip(value: str) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if "." in raw:
        parts = raw.split(".")
        if len(parts) == 4:
            return f"{parts[0]}.{parts[1]}.x.x"
    if ":" in raw:
        return raw.split(":")[0][:8] + ":…"
    return "masked"


@dataclass
class QRAttempt:
    attempt_id: str
    token: str
    actor: str
    role: str
    session_id: str | None
    case_reference: str | None
    diagnostic_session_id: int | None
    created_at: str
    created_monotonic: float
    expires_at: str
    expires_monotonic: float
    state: str = "pending"
    redeemed_at: str | None = None
    connected_at: str | None = None
    device_ref: str | None = None
    device_serial_masked: str | None = None
    device_model: str | None = None
    remote_session_id: str | None = None
    failure_reason: str = ""
    cancel_reason: str = ""
    redeemed_by_ip_hint: str = ""

    @property
    def expired(self) -> bool:
        return time.monotonic() >= self.expires_monotonic

    def public(self, *, now: float | None = None) -> dict:
        now = time.monotonic() if now is None else now
        remaining = max(0, int(self.expires_monotonic - now))
        # Never expose token.
        return {
            "attempt_id": self.attempt_id,
            "state": self.state,
            "created_at": self.created_at,
            "expires_at": self.expires_at,
            "expires_in_seconds": remaining,
            "expired": remaining == 0 or self.state == "expired",
            "redeemed": self.redeemed_at is not None,
            "redeemed_at": self.redeemed_at,
            "connected": self.state == "connected",
            "connected_at": self.connected_at,
            "device_ref": self.device_ref,
            "device_serial_masked": self.device_serial_masked,
            "device_model": self.device_model,
            "remote_session_id": self.remote_session_id,
            "failure_reason": self.failure_reason,
            "cancel_reason": self.cancel_reason,
            "case_reference": self.case_reference,
            "diagnostic_session_id": self.diagnostic_session_id,
        }


class QRConnectService:
    """In-process QR attempt store and state machine."""

    def __init__(self, *, remote_service, connectivity_service=None):
        self.remote = remote_service
        self.connectivity = connectivity_service
        self._attempts: dict[str, QRAttempt] = {}
        self._lock = threading.Lock()

    def _require(self, identity, action):
        if not identity or not identity.get("actor"):
            raise PermissionError("authentication is required")
        if self.connectivity is not None:
            # ConnectivityWorkspaceService._require expects an action key like
            # view/connect and enforces RBAC itself.
            self.connectivity._require(identity, action)
            return self.connectivity._identity(identity)
        return identity

    def _role(self, identity):
        if self.connectivity is not None:
            try:
                resolved = self.connectivity._identity(identity)
                return resolved.get("role")
            except Exception:
                return None
        return (identity or {}).get("role")

    def _record(self, action, identity, outcome, *, attempt=None, **details):
        if self.connectivity is None:
            return
        safe = {}
        for key, value in details.items():
            if value is None:
                continue
            lowered = key.lower()
            if any(s in lowered for s in ("token", "secret", "password", "payload", "qr")):
                continue
            safe[key] = value
        target = attempt.attempt_id if attempt is not None else ""
        try:
            self.connectivity._record(
                f"qr.{action}", identity, outcome, target_id=target, **safe
            )
        except Exception:
            pass

    def _prune(self, now: float) -> None:
        for attempt in list(self._attempts.values()):
            if attempt.state == "pending" and attempt.expired:
                attempt.state = "expired"
                attempt.failure_reason = "expired"
        terminal = [
            a for a in self._attempts.values()
            if a.state in {"expired", "failed", "cancelled", "connected"}
        ]
        terminal.sort(key=lambda a: a.created_monotonic)
        for old in terminal[:-50]:
            if now - old.created_monotonic > 3600:
                self._attempts.pop(old.attempt_id, None)

    def _get_locked(self, attempt_id: str) -> QRAttempt:
        attempt = self._attempts.get(str(attempt_id or ""))
        if attempt is None:
            raise QRAttemptNotFound("QR connection attempt was not found")
        if attempt.state == "pending" and attempt.expired:
            attempt.state = "expired"
            attempt.failure_reason = "expired"
        return attempt

    def _connect_url(self, attempt: QRAttempt, *, base_url: str | None) -> str:
        base = (base_url or "").rstrip("/")
        path = f"/remote/connect/{attempt.attempt_id}?t={attempt.token}"
        return (base + path) if base else path

    def _qr_payload(self, attempt: QRAttempt, *, base_url: str | None) -> str:
        return self._connect_url(attempt, base_url=base_url)

    def _qr_svg(self, payload: str) -> str:
        # Render a real scannable QR (SVG) server-side. segno is a small,
        # maintained, permissively licensed QR library (BSD).
        try:
            import io
            import segno
            qr = segno.make(payload, error='m')
            buff = io.BytesIO()
            qr.save(buff, kind='svg', xmldecl=False, svgns=True, scale=6, border=2, dark='#111827', light='#ffffff')
            return buff.getvalue().decode('utf-8')
        except Exception as exc:
            raise QRAttemptError(f"QR code could not be rendered: {exc}") from exc

    def _qr_text(self, attempt: QRAttempt) -> str:
        return (
            f"Penrose connect code: {attempt.attempt_id} "
            f"(expires {attempt.expires_at} UTC). "
            "Scan the QR or open the connect page shown on the workstation."
        )

    def create(self, identity, *, session_id=None, case_reference=None,
               diagnostic_session_id=None, base_url=None):
        resolved = self._require(identity, CONTROL_ACTION)
        session_id = str(session_id).strip() if session_id else None
        if session_id:
            session = self.remote._session(session_id)  # noqa: SLF001
            self.remote._owned(identity, session)        # noqa: SLF001
            case_reference = case_reference or session.case_reference
            diagnostic_session_id = diagnostic_session_id or session.diagnostic_session_id
        now = time.monotonic()
        with self._lock:
            self._prune(now)
            for attempt in self._attempts.values():
                if attempt.actor != resolved.get("actor"):
                    continue
                if session_id and attempt.session_id != session_id:
                    continue
                if attempt.state == "pending":
                    attempt.state = "cancelled"
                    attempt.cancel_reason = "replaced"
                    attempt.failure_reason = "replaced"
                    self._record("replaced", identity, "completed", attempt=attempt)
            attempt = QRAttempt(
                attempt_id=_new_id(),
                token=_new_token(),
                actor=resolved["actor"],
                role=resolved["role"],
                session_id=session_id,
                case_reference=case_reference,
                diagnostic_session_id=diagnostic_session_id,
                created_at=_iso_now(),
                created_monotonic=now,
                expires_at=datetime.fromtimestamp(
                    time.time() + ATTEMPT_TTL_SECONDS, UTC
                ).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z",
                expires_monotonic=now + ATTEMPT_TTL_SECONDS,
            )
            self._attempts[attempt.attempt_id] = attempt
        self._record("create", identity, "completed", attempt=attempt, session_id=session_id or "")
        payload = attempt.public(now=now)
        qr_payload = self._qr_payload(attempt, base_url=base_url)
        payload["qr_payload"] = qr_payload
        payload["qr_text"] = self._qr_text(attempt)
        payload["connect_url"] = self._connect_url(attempt, base_url=base_url)
        payload["qr_svg"] = self._qr_svg(qr_payload)
        return payload

    def status(self, identity, attempt_id: str) -> dict:
        resolved = self._require(identity, VIEW_ACTION)
        with self._lock:
            attempt = self._get_locked(attempt_id)
            if attempt.actor != resolved.get("actor") and resolved.get("role") != "administrator":
                raise PermissionError("this QR attempt belongs to another operator")
            return attempt.public()

    def status_for_token(self, attempt_id: str, token: str) -> dict:
        with self._lock:
            attempt = self._get_locked(attempt_id)
            # Token possession is required even for terminal states. State
            # transitions (not token clearing) invalidate the QR for redeem.
            if not attempt.token or not secrets.compare_digest(attempt.token, str(token or "")):
                raise QRAttemptRejected("QR code is not valid")
            return attempt.public()

    def redeem(self, attempt_id: str, token: str, *, source_ip: str = "") -> dict:
        now = time.monotonic()
        with self._lock:
            attempt = self._get_locked(attempt_id)
            if not attempt.token or not secrets.compare_digest(attempt.token, str(token or "")):
                self._record(
                    "redeem", {"actor": "unknown", "role": ""}, "rejected",
                    attempt=attempt, reason="invalid_token",
                )
                raise QRAttemptRejected(
                    "QR code is not valid. Request a new QR code from the workstation."
                )
            if attempt.state in {"connected", "cancelled", "failed", "expired"}:
                raise QRAttemptRejected(
                    f"QR code is {attempt.state}. Request a new QR code from the workstation."
                )
            if attempt.expired:
                attempt.state = "expired"
                attempt.failure_reason = "expired"
                self._record(
                    "redeem", {"actor": attempt.actor, "role": attempt.role}, "expired",
                    attempt=attempt,
                )
                raise QRAttemptRejected(
                    "QR code has expired. Request a new QR code from the workstation."
                )
            if attempt.redeemed_at is not None:
                return attempt.public(now=now)
            attempt.state = "waiting_for_device"
            attempt.redeemed_at = _iso_now()
            attempt.redeemed_by_ip_hint = _mask_ip(source_ip)
            self._record(
                "redeem", {"actor": attempt.actor, "role": attempt.role}, "completed",
                attempt=attempt, source_ip_hint=attempt.redeemed_by_ip_hint,
            )
            return attempt.public(now=now)

    def mark_connected(self, attempt_id: str, *, device_ref: str, serial_masked: str,
                       model: str, remote_session_id: str | None) -> dict:
        with self._lock:
            attempt = self._get_locked(attempt_id)
            if attempt.state not in {"waiting_for_device", "connecting", "pending"}:
                if attempt.state == "connected":
                    return attempt.public()
                raise QRAttemptRejected(
                    f"QR attempt cannot be marked connected from state {attempt.state}"
                )
            attempt.state = "connected"
            attempt.connected_at = _iso_now()
            attempt.device_ref = device_ref
            attempt.device_serial_masked = serial_masked
            attempt.device_model = model
            attempt.remote_session_id = remote_session_id
            self._record(
                "connected", {"actor": attempt.actor, "role": attempt.role}, "completed",
                attempt=attempt, device_ref=device_ref, serial_masked=serial_masked,
                remote_session_id=remote_session_id or "",
            )
            return attempt.public()

    def mark_failed(self, attempt_id: str, reason: str) -> dict:
        with self._lock:
            attempt = self._attempts.get(str(attempt_id or ""))
            if attempt is None:
                raise QRAttemptNotFound("QR connection attempt was not found")
            if attempt.state == "connected":
                return attempt.public()
            attempt.state = "failed"
            attempt.failure_reason = str(reason)[:200]
            self._record(
                "failed", {"actor": attempt.actor, "role": attempt.role}, "failed",
                attempt=attempt, reason=attempt.failure_reason,
            )
            return attempt.public()

    def cancel(self, identity, attempt_id: str, *, reason: str = "cancelled") -> dict:
        resolved = self._require(identity, CONTROL_ACTION)
        with self._lock:
            attempt = self._get_locked(attempt_id)
            if attempt.actor != resolved.get("actor") and resolved.get("role") != "administrator":
                raise PermissionError("this QR attempt belongs to another operator")
            if attempt.state == "connected":
                raise QRAttemptRejected("A connected attempt cannot be cancelled")
            attempt.state = "cancelled"
            attempt.cancel_reason = str(reason)[:120]
            attempt.failure_reason = attempt.cancel_reason
        self._record("cancel", identity, "completed", attempt=attempt, reason=attempt.cancel_reason)
        return attempt.public()

    def regenerate(self, identity, attempt_id: str, *, base_url: str | None = None) -> dict:
        resolved = self._require(identity, CONTROL_ACTION)
        with self._lock:
            old = self._get_locked(attempt_id)
            if old.actor != resolved.get("actor") and resolved.get("role") != "administrator":
                raise PermissionError("this QR attempt belongs to another operator")
            session_id = old.session_id
            case_reference = old.case_reference
            diagnostic_session_id = old.diagnostic_session_id
            if old.state in {"pending", "waiting_for_device", "connecting"}:
                old.state = "cancelled"
                old.cancel_reason = "regenerated"
                old.failure_reason = "regenerated"
                self._record("cancel", identity, "completed", attempt=old, reason="regenerated")
        return self.create(
            identity, session_id=session_id, case_reference=case_reference,
            diagnostic_session_id=diagnostic_session_id, base_url=base_url,
        )

    def complete_with_device(self, identity, attempt_id: str, *, device_ref: str | None = None):
        """Connect a real ADB device and open a remote session.

        Never marks connected until the remote workstation session is actually
        opened (which requires an authorized ADB device).
        """
        resolved = self._require(identity, CONTROL_ACTION)
        with self._lock:
            attempt = self._get_locked(attempt_id)
            if attempt.actor != resolved.get("actor") and resolved.get("role") != "administrator":
                raise PermissionError("this QR attempt belongs to another operator")
            if attempt.state in {"cancelled", "expired", "failed"}:
                raise QRAttemptRejected(f"QR code is {attempt.state}")
            if attempt.state == "connected":
                return attempt.public()
            if attempt.expired:
                attempt.state = "expired"
                attempt.failure_reason = "expired"
                raise QRAttemptRejected("QR code has expired")
            if attempt.redeemed_at is None:
                raise QRAttemptRejected("QR code has not been scanned/confirmed yet")
            attempt.state = "connecting"
            session_id = attempt.session_id
            case_reference = attempt.case_reference
            diagnostic_session_id = attempt.diagnostic_session_id

        chosen_ref = device_ref
        chosen_summary = None
        try:
            devices = self.remote.devices(identity).get("devices", [])
        except Exception:
            devices = []
        if chosen_ref:
            chosen_summary = next((d for d in devices if d.get("device_ref") == chosen_ref), None)
        if chosen_summary is None:
            authorized = [d for d in devices if d.get("state") == "authorized"]
            if len(authorized) == 1:
                chosen_summary = authorized[0]
                chosen_ref = chosen_summary.get("device_ref")
            elif len(authorized) > 1:
                self.mark_failed(attempt_id, "multiple_devices")
                raise QRAttemptError(
                    "More than one authorized device is connected. Select the target device on the workstation and try again."
                )
        if not chosen_summary or not chosen_ref:
            self.mark_failed(attempt_id, "no_authorized_device")
            raise QRAttemptError(
                "No authorized ADB device was found. Connect the phone by USB or Wireless debugging (already paired/connected), ensure USB debugging is authorized on the phone, then try again."
            )

        try:
            if session_id:
                rs = self.remote.refresh(identity, session_id)
                remote_session_id = rs.get("session_id")
            else:
                rs = self.remote.connect(
                    identity, chosen_ref, consent=True,
                    case_reference=case_reference,
                    diagnostic_session_id=diagnostic_session_id,
                )
                remote_session_id = rs.get("session_id")
        except Exception as exc:
            self.mark_failed(attempt_id, "connect_failed")
            raise QRAttemptError(
                f"Device was found but the workstation session could not be opened: {exc}"
            ) from exc

        model = chosen_summary.get("model") or chosen_summary.get("manufacturer") or "Android device"
        serial_masked = chosen_summary.get("serial_masked") or ""
        return self.mark_connected(
            attempt_id, device_ref=chosen_ref, serial_masked=serial_masked,
            model=model, remote_session_id=remote_session_id,
        )
