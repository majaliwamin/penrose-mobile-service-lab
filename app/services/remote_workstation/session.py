"""Remote-workstation session orchestration.

This module owns consent, device authorization, stream lifecycle, input
transport, recording, evidence and audit for Phase 24. It never fabricates a
device, frame or result: every state transition is driven by an ADB response,
an authenticated agent handshake or an explicit technician action.
"""

from __future__ import annotations

import re
import secrets
import threading
import time
import uuid
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime

from app.services.connectivity.validation import stable_device_id

from .adb import ADBClient, ADBCommandError, ADBError, ADBUnavailable, is_mp4
from .config import RemoteWorkstationConfig
from .enrollment import BrowserPairingManager, QREnrollmentManager
from .evidence import EvidenceError, EvidenceStore, validate_case_reference
from .lan import (
    LanListenerError,
    LanStreamListener,
    create_lan_certificate,
    lan_addresses,
)
from .mapping import (
    FrameGeometry,
    MappingError,
    normalized_point,
    panel_dimensions,
)
from .stream import MirrorStream, StreamError

VIEW_PERMISSION = "diagnostics.view"
CONTROL_PERMISSION = "diagnostics.run"

STATES = {
    "connected", "awaiting_device", "awaiting_consent", "starting", "streaming", "interrupted",
    "stopped", "aborted",
}

KEY_CODES = {
    "home": "KEYCODE_HOME",
    "back": "KEYCODE_BACK",
    "recent": "KEYCODE_APP_SWITCH",
    "enter": "KEYCODE_ENTER",
    "delete": "KEYCODE_DEL",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
    "power": "KEYCODE_POWER",
    "wake": "KEYCODE_WAKEUP",
}

INPUT_KINDS = {
    "tap", "longpress", "swipe", "scroll", "key", "text", "rotate", "power",
}

SAFE_TEXT = re.compile(r"^[\x20-\x7e]{1,200}$")


class RemoteWorkstationError(ValueError):
    """A request cannot be completed safely."""


class SessionNotFound(RemoteWorkstationError):
    """The session is not known to this process."""


class SessionStateError(RemoteWorkstationError):
    """The session is not in a state that permits the action."""


class InputRejected(RemoteWorkstationError):
    """An input command failed validation or was refused by the transport."""


class SessionOwnershipError(PermissionError):
    """The caller does not own the session."""


def _iso_now():
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


@dataclass
class RecordingState:
    remote_path: str
    started_at: str
    started_monotonic: float
    size: str
    bitrate: int
    process: object = None


@dataclass
class RemoteSession:
    session_id: str
    token: str
    actor: str
    role: str
    serial: str
    device_ref: str
    transport: str
    connection: str
    device: dict
    created_at: str
    created_monotonic: float
    state: str = "connected"
    case_reference: str | None = None
    diagnostic_session_id: int | None = None
    consent: dict = field(default_factory=dict)
    forward_port: int | None = None
    stream: MirrorStream | None = None
    lan_listener: LanStreamListener | None = None
    attach_lock: threading.Lock = field(default_factory=threading.Lock)
    stream_started_at: str | None = None
    last_error: str = ""
    last_input: dict | None = None
    last_input_error: str = ""
    last_seq: int = 0
    input_count: int = 0
    rate: deque = field(default_factory=deque)
    rotation_settings: dict = field(default_factory=dict)
    recording: RecordingState | None = None
    reconnects: int = 0
    agent_installed: bool = False
    generation_seen: int = 0
    tickets: dict = field(default_factory=dict)
    snapshot_times: deque = field(default_factory=deque)
    last_used: float = field(default_factory=time.monotonic)
    ended_at: str | None = None
    end_reason: str = ""

    @property
    def duration_seconds(self) -> float:
        end = time.monotonic()
        return round(max(0.0, end - self.created_monotonic), 1)


class RemoteWorkstationService:
    def __init__(self, db_path=None, *, config=None, adb=None, audit=None,
                 rbac=None, diagnostics=None, connectivity=None,
                 workspace_root=None, evidence=None, stream_factory=None):
        self.db_path = db_path
        self.config = config or RemoteWorkstationConfig.load(root=workspace_root)
        self.adb = adb or ADBClient(self.config.adb_path, timeout=15)
        self.audit = audit
        self.rbac = rbac
        self.diagnostics = diagnostics
        self.connectivity = connectivity
        self.evidence_store = evidence or EvidenceStore(self.config.evidence_dir)
        self.stream_factory = stream_factory or MirrorStream
        self._sessions: dict[str, RemoteSession] = {}
        self._lock = threading.RLock()
        self._closed = False
        self.enrollment = QREnrollmentManager()
        self.browser_pairing = BrowserPairingManager()

    # ---------------------------------------------------------------- helpers
    def _identity(self, identity=None):
        identity = identity or {}
        return {
            "actor": str(identity.get("actor") or "local-user"),
            "role": str(identity.get("role") or "administrator"),
        }

    def _require(self, identity, permission):
        resolved = self._identity(identity)
        if self.rbac is not None:
            self.rbac.require(resolved["role"], permission)
        return resolved

    def _record(self, action, identity, outcome, *, target_id="", **details):
        if self.audit is None:
            return None
        resolved = self._identity(identity)
        try:
            return self.audit.record(
                f"remote.{action}",
                actor=resolved["actor"],
                role=resolved["role"],
                target_type="remote_session",
                target_id=str(target_id or ""),
                outcome=outcome,
                **details,
            )
        except Exception:  # noqa: BLE001 - audit failure must not fake success
            return None

    def _enabled(self):
        self.config.require_enabled()

    @staticmethod
    def _clean(text, limit=80):
        value = re.sub(r"[^\x20-\x7e]", "", str(text or ""))
        return value[:limit]

    def _session(self, session_id):
        session = self._sessions.get(str(session_id))
        if session is None:
            raise SessionNotFound("remote session was not found")
        return session

    def _owned(self, identity, session):
        resolved = self._identity(identity)
        if resolved["role"] == "administrator":
            return resolved
        if session.actor != resolved["actor"]:
            self._record(
                "access", identity, "blocked", target_id=session.session_id,
                reason="not_session_owner",
            )
            raise SessionOwnershipError(
                "only the technician who started this session can use it"
            )
        return resolved

    def _frame_geometry(self, session):
        panel = session.device.get("panel") or {}
        rotation = session.device.get("rotation") or 0
        health = session.stream.health() if session.stream else {}
        frame_width = int(health.get("width") or panel.get("width") or 0)
        frame_height = int(health.get("height") or panel.get("height") or 0)
        rotation = int(health.get("rotation", rotation) or 0)
        panel_width, panel_height = panel_dimensions(
            panel.get("width") or frame_width,
            panel.get("height") or frame_height,
            rotation,
        )
        return FrameGeometry(
            frame_width=max(1, frame_width),
            frame_height=max(1, frame_height),
            panel_width=max(1, panel_width),
            panel_height=max(1, panel_height),
            rotation=rotation,
        )

    def _device_public(self, session):
        device = dict(session.device)
        return {
            "device_ref": session.device_ref,
            "serial_masked": device.get("serial_masked"),
            "manufacturer": device.get("manufacturer"),
            "model": device.get("model"),
            "android": device.get("android"),
            "brand": device.get("brand"),
            "device_code": device.get("device_code"),
            "product": device.get("product"),
            "platform_board": device.get("platform_board"),
            "hardware": device.get("hardware"),
            "build_id": device.get("build_id"),
            "fingerprint": device.get("fingerprint"),
            "sdk": device.get("sdk"),
            "abi": device.get("abi"),
            "abis": device.get("abis") or [],
            "soc_manufacturer": device.get("soc_manufacturer"),
            "soc_model": device.get("soc_model"),
            "profile": device.get("profile"),
            "connection": session.connection,
            "transport": session.transport,
            "adb_state": device.get("state"),
            "battery": device.get("battery"),
            "panel": device.get("panel"),
            "rotation": device.get("rotation"),
        }

    def _apply_hello_identity(self, session, hello, *, default_model=""):
        """Copy verified hello identity into the session without inventing fields."""
        device = session.device
        for hello_key, device_key in (
            ("model", "model"),
            ("manufacturer", "manufacturer"),
            ("android", "android"),
            ("brand", "brand"),
            ("device", "device_code"),
            ("product", "product"),
            ("board", "platform_board"),
            ("hardware", "hardware"),
            ("build_id", "build_id"),
        ):
            value = hello.get(hello_key)
            if value:
                device[device_key] = value
        if not device.get("model") and default_model:
            device["model"] = default_model
        profile = hello.get("profile") or {}
        if profile:
            device["profile"] = profile
            for key in ("fingerprint", "sdk", "soc_manufacturer", "soc_model"):
                if profile.get(key) not in (None, ""):
                    device[key] = profile[key]
            if profile.get("abis"):
                device["abis"] = profile["abis"]
                device["abi"] = profile["abis"][0]
            battery = profile.get("battery") or {}
            if battery.get("level") is not None or battery.get("charging") is not None:
                device["battery"] = {
                    "level": battery.get("level"),
                    "status": battery.get("status") or (
                        "charging" if battery.get("charging") else ""
                    ),
                    "external_power": bool(battery.get("external_power")),
                    "charging": battery.get("charging"),
                    "plugged": battery.get("plugged") or "",
                    "health": battery.get("health") or "",
                    "temperature_c": battery.get("temperature_c"),
                    "voltage_mv": battery.get("voltage_mv"),
                }
        device["panel"] = {
            "width": hello.get("panel_width"),
            "height": hello.get("panel_height"),
        }
        device["rotation"] = hello.get("rotation")

    @staticmethod
    def _close_lan_listener(session):
        listener = session.lan_listener
        session.lan_listener = None
        if listener is not None:
            try:
                listener.close()
            except OSError:
                pass

    def _public(self, session):
        health = session.stream.health() if session.stream else None
        recording = None
        if session.recording is not None:
            recording = {
                "active": True,
                "started_at": session.recording.started_at,
                "duration_seconds": round(
                    time.monotonic() - session.recording.started_monotonic, 1
                ),
                "size": session.recording.size,
            }
        return {
            "session_id": session.session_id,
            "state": session.state,
            "state_reason": session.last_error or "",
            "device": self._device_public(session),
            "operator": session.actor,
            "case_reference": session.case_reference,
            "diagnostic_session_id": session.diagnostic_session_id,
            "created_at": session.created_at,
            "duration_seconds": session.duration_seconds,
            "stream_started_at": session.stream_started_at,
            "stream": health,
            "recording": recording,
            "last_input": session.last_input,
            "last_input_error": session.last_input_error,
            "input_count": session.input_count,
            "reconnects": session.reconnects,
            "generation": health.get("generation", 0) if health else 0,
            "rotation": self._frame_geometry(session).rotation,
            "ended_at": session.ended_at,
            "end_reason": session.end_reason,
            "empty": False,
        }

    # ------------------------------------------------------------------ status
    def status(self, identity=None):
        self._require(identity, VIEW_PERMISSION)
        apk = self.config.apk_path
        agent_present = bool(apk and apk.is_file())
        active = [
            session for session in self._sessions.values()
            if session.state in {"connected", "awaiting_device", "awaiting_consent", "starting",
                                 "streaming", "interrupted"}
        ]
        return {
            "feature": "phase24_remote_workstation",
            "enabled": self.config.enabled,
            "agent_apk_present": agent_present,
            "agent_apk_name": apk.name if apk else None,
            "adb": self.adb.resolve(),
            "limits": {
                "max_sessions": self.config.max_sessions,
                "input_per_second": self.config.input_per_second,
                "max_text_length": self.config.max_text_length,
                "recording_time_limit": self.config.recording_time_limit,
            },
            "active_sessions": len(active),
            "lan_addresses": lan_addresses(),
            "protocol": self.config.protocol,
            "safety": {
                "read_only_diagnostics_preserved": True,
                "input_requires_explicit_permission": CONTROL_PERMISSION,
                "consent_required": True,
                "screen_content_logged": False,
                "keystrokes_logged": False,
                "secure_windows_not_bypassed": True,
            },
        }

    # ----------------------------------------------------------------- devices
    def devices(self, identity=None):
        self._enabled()
        self._require(identity, VIEW_PERMISSION)
        self._prune()
        try:
            summaries = self.adb.devices()
        except ADBUnavailable as exc:
            return {
                "devices": [],
                "adb": {
                    "available": False,
                    "reason": str(exc),
                },
            }
        active = {
            session.serial: session
            for session in self._sessions.values()
            if session.state in {"connected", "awaiting_device", "awaiting_consent", "starting",
                                 "streaming", "interrupted"}
        }
        rows = []
        for summary in summaries:
            details = {}
            if summary.state == "authorized":
                try:
                    details = self.adb.identity(summary.serial, summary)
                except ADBError as exc:
                    details = {"error": str(exc)}
            pairing = "not_applicable"
            if summary.transport == "wifi_adb":
                try:
                    pairing = self.adb.pairing_state(summary.serial)
                except ADBError:
                    pairing = "unknown"
            session = active.get(summary.serial)
            rows.append({
                "device_ref": stable_device_id(summary.serial),
                "serial_masked": summary.serial_masked,
                "state": summary.state,
                "transport": summary.transport,
                "connection": summary.connection,
                "pairing": pairing,
                "model": details.get("model") or summary.model,
                "manufacturer": details.get("manufacturer"),
                "android": details.get("android"),
                "battery": details.get("battery"),
                "panel": details.get("panel"),
                "rotation": details.get("rotation"),
                "session_id": session.session_id if session else None,
                "session_state": session.state if session else None,
                "connection_duration_seconds": (
                    session.duration_seconds if session else None
                ),
            })
        return {"devices": rows, "adb": {"available": True}}

    # ------------------------------------------------------------- connection
    def connect(self, identity, device_ref, *, consent, case_reference=None,
                diagnostic_session_id=None):
        self._enabled()
        resolved = self._require(identity, CONTROL_PERMISSION)
        if consent is not True:
            raise RemoteWorkstationError(
                "explicit technician consent is required to open a session"
            )
        case_reference = validate_case_reference(case_reference)
        diagnostic_session_id = self._diagnostic_id(diagnostic_session_id)
        with self._lock:
            self._prune()
            active = [
                session for session in self._sessions.values()
                if session.state in {
                    "connected", "awaiting_device", "awaiting_consent", "starting", "streaming",
                    "interrupted",
                }
            ]
            if len(active) >= self.config.max_sessions:
                self._record(
                    "connect", identity, "blocked", reason="session_limit_reached"
                )
                raise RemoteWorkstationError(
                    "the maximum number of concurrent remote sessions is reached"
                )
            summary, details = self._device_for(device_ref)
            if summary.state != "authorized":
                raise RemoteWorkstationError(
                    f"the device is {summary.state}; remote control needs an "
                    "authorized ADB connection"
                )
            session = RemoteSession(
                session_id="rs-" + uuid.uuid4().hex[:16],
                token=secrets.token_urlsafe(32),
                actor=resolved["actor"],
                role=resolved["role"],
                serial=summary.serial,
                device_ref=device_ref,
                transport=summary.transport,
                connection=summary.connection,
                device=details,
                created_at=_iso_now(),
                created_monotonic=time.monotonic(),
                case_reference=case_reference,
                diagnostic_session_id=diagnostic_session_id,
                consent={
                    "recorded": True,
                    "at": _iso_now(),
                    "actor": resolved["actor"],
                    "scope": "live screen capture and technician input",
                },
            )
            self._sessions[session.session_id] = session
        self._record(
            "session_connected", identity, "completed",
            target_id=session.session_id,
            device_ref=device_ref,
            transport=session.connection,
            model=self._clean(session.device.get("model")),
            case_reference=case_reference or "",
        )
        payload = self._public(session)
        payload["session_token"] = session.token
        payload["next"] = (
            "start mirroring; the handset will ask for screen-capture consent"
        )
        return payload

    def create_qr_session(self, identity, *, consent, case_reference=None,
                          diagnostic_session_id=None):
        """Create a pending LAN-only session without requiring ADB pairing."""
        self._enabled()
        resolved = self._require(identity, CONTROL_PERMISSION)
        if consent is not True:
            raise RemoteWorkstationError(
                "explicit technician consent is required to open a session"
            )
        case_reference = validate_case_reference(case_reference)
        diagnostic_session_id = self._diagnostic_id(diagnostic_session_id)
        with self._lock:
            self._prune()
            active = [
                item for item in self._sessions.values()
                if item.state in {"connected", "awaiting_device", "awaiting_consent", "starting",
                                  "streaming", "interrupted"}
            ]
            if len(active) >= self.config.max_sessions:
                raise RemoteWorkstationError(
                    "the maximum number of concurrent remote sessions is reached"
                )
            session = RemoteSession(
                session_id="rs-" + uuid.uuid4().hex[:16],
                token=secrets.token_urlsafe(32),
                actor=resolved["actor"],
                role=resolved["role"],
                serial="",
                device_ref="qr-pending",
                transport="qr",
                connection="lan",
                device={
                    "model": "Waiting for Android device",
                    "manufacturer": "",
                    "android": "",
                    "panel": {},
                },
                created_at=_iso_now(),
                created_monotonic=time.monotonic(),
                state="awaiting_device",
                case_reference=case_reference,
                diagnostic_session_id=diagnostic_session_id,
                consent={
                    "recorded": True,
                    "at": _iso_now(),
                    "actor": resolved["actor"],
                    "scope": "live screen capture and technician input",
                },
            )
            session.device_ref = "qr-" + session.session_id
            self._sessions[session.session_id] = session
        self._record(
            "qr_session_created", identity, "awaiting_device",
            target_id=session.session_id, case_reference=case_reference or "",
        )
        payload = self._public(session)
        payload["session_token"] = session.token
        payload["next"] = "scan the QR code with the installed Penrose Android Agent"
        return payload

    def prepare_lan_enrollment(self, identity, session_id, *, advertised_host=None):
        """Open a LAN listener that waits for the agent's authenticated hello.

        The listener keeps accepting while the QR code is valid and terminates
        TLS with a fresh self-signed certificate; the QR code carries its SHA-256
        fingerprint so the agent can pin it. A failed or stray handshake closes
        only that socket; the session stays pending until a verified hello arrives
        or the listener deadline expires. The session only becomes ``streaming``
        after the token digest and session id match.
        """
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if session.state == "stopped":
            raise SessionStateError("the session has ended")
        if session.state in {"awaiting_consent", "starting"}:
            raise SessionStateError(
                "wait for screen-capture consent before QR enrollment"
            )
        self._close_lan_listener(session)
        if session.transport in {"qr", "lan_qr"} and session.state == "interrupted":
            session.state = "awaiting_device"
            session.last_error = ""

        def accept_device(sock):
            try:
                stream = self.stream_factory(
                    None, session.token, session.session_id,
                    queue_size=self.config.stream_queue,
                    connected_socket=sock,
                )
                hello = stream.open(timeout=12.0)
                with session.attach_lock:
                    if session.state == "stopped":
                        stream.close()
                        return True
                    if session.stream is not None:
                        session.stream.close()
                    session.stream = stream
                    session.state = "streaming"
                    self.enrollment.mark_connected(session.session_id)
                    session.last_error = ""
                    session.transport = "lan_qr"
                    session.connection = "lan"
                    self._apply_hello_identity(
                        session, hello, default_model="Android device"
                    )
                    session.generation_seen = stream.generation
                    session.device_ref = "qr-" + session.session_id
                    if session.stream_started_at:
                        session.reconnects += 1
                    else:
                        session.stream_started_at = _iso_now()
                self._record(
                    "lan_stream_started",
                    {"actor": session.actor, "role": session.role},
                    "completed", target_id=session.session_id,
                    model=self._clean(hello.get("model")),
                    manufacturer=self._clean(hello.get("manufacturer")),
                    reconnects=session.reconnects,
                    tls="pinned_sha256",
                )
                return True
            except (StreamError, OSError) as exc:
                message = self._clean(exc, 240)
                if session.state != "stopped":
                    session.last_error = message
                    self._record(
                        "lan_handshake_rejected",
                        {"actor": session.actor, "role": session.role},
                        "rejected", target_id=session.session_id,
                        reason=message,
                    )
                try:
                    sock.close()
                except OSError:
                    pass
                return False

        try:
            certificate = create_lan_certificate()
            listener = LanStreamListener(
                accept_device,
                deadline=self.enrollment.ttl_seconds,
                ssl_context=certificate.server_context(),
            )
        except (OSError, LanListenerError) as exc:
            raise RemoteWorkstationError(
                "could not open a TLS LAN listener; check workstation firewall, "
                "the cryptography package and port permissions (allow inbound TCP "
                "for Python on the private network)"
            ) from exc
        session.lan_listener = listener
        return {
            "host": str(advertised_host or listener.host),
            "port": listener.port,
            "state": "waiting",
            "tls_fingerprint": certificate.fingerprint,
        }

    def cancel_qr_enrollment(self, identity, session_id, attempt_id):
        """Cancel one enrollment attempt and close the waiting LAN listener."""
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        result = self.enrollment.cancel(attempt_id, session_id=session_id)
        self._close_lan_listener(session)
        if session.transport in {"qr", "lan_qr"} and session.state == "awaiting_device":
            session.state = "interrupted"
            session.last_error = "QR enrollment was cancelled"
        self._record(
            "qr_enrollment_cancelled", identity, "completed",
            target_id=session_id,
        )
        return result

    def _device_for(self, device_ref):
        summaries = self.adb.devices()
        for summary in summaries:
            if stable_device_id(summary.serial) == str(device_ref):
                details = self.adb.identity(summary.serial, summary)
                return summary, details
        raise RemoteWorkstationError(
            "the selected device is no longer visible to ADB"
        )

    @staticmethod
    def _diagnostic_id(value):
        if value in (None, ""):
            return None
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise RemoteWorkstationError(
                "diagnostic session id must be an integer"
            ) from exc
        if number < 1:
            raise RemoteWorkstationError(
                "diagnostic session id must be positive"
            )
        return number

    def start(self, identity, session_id):
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if session.state in {"streaming", "starting"}:
            return self._public(session)
        apk = self.config.apk_path
        if apk is None or not apk.is_file():
            raise RemoteWorkstationError(
                "the Penrose capture agent APK is not built. Run "
                "scripts/build_android_agent.ps1 (or set "
                "PENROSE_REMOTE_AGENT_APK) and retry."
            )
        try:
            if not session.agent_installed:
                installed = self.adb.package_installed(
                    session.serial, self.config.agent_package
                )
                if not installed:
                    self._record(
                        "agent_install", identity, "started",
                        target_id=session.session_id,
                    )
                    self.adb.install(session.serial, apk)
                    self._record(
                        "agent_install", identity, "completed",
                        target_id=session.session_id,
                    )
                session.agent_installed = True
            session.rotation_settings = self.adb.rotation_settings(session.serial)
            self.adb.start_activity(
                session.serial,
                f"{self.config.agent_package}/.MainActivity",
                extras=(
                    ("--es", "penrose_session_token", session.token),
                    ("--es", "penrose_session_id", session.session_id),
                    ("--ei", "penrose_bitrate", self.config.default_bitrate),
                    ("--ei", "penrose_fps", self.config.default_fps),
                ),
            )
        except (ADBError, OSError) as exc:
            session.state = "interrupted"
            session.last_error = str(exc)
            self._record(
                "start", identity, "failed", target_id=session.session_id,
                reason=type(exc).__name__,
            )
            raise RemoteWorkstationError(str(exc)) from exc
        session.state = "awaiting_consent"
        session.last_error = ""
        self._record(
            "start", identity, "awaiting_consent",
            target_id=session.session_id,
        )
        self._attach(session, timeout=2.0)
        payload = self._public(session)
        if session.state != "streaming":
            payload["next"] = (
                "On the handset, accept the MediaProjection prompt and tap "
                "Start now. Keep the Penrose agent notification visible."
            )
        return payload

    def refresh(self, identity, session_id):
        """Poll the session; attempt to attach the stream when consent is ready."""
        self._enabled()
        self._require(identity, VIEW_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if session.stream is not None and not session.stream.health().get(
            "connected"
        ):
            stream = session.stream
            session.stream = None
            try:
                stream.close()
            except StreamError:
                pass
            if session.state == "streaming":
                session.state = "interrupted"
                session.last_error = (
                    stream.health().get("last_error") or "stream disconnected"
                )
        if (
            session.state in {"awaiting_consent", "starting", "interrupted"}
            and session.transport not in {"qr", "lan_qr"}
        ):
            self._attach(session, timeout=1.0)
        if session.state in {"awaiting_device", "streaming"}:
            session.last_used = time.monotonic()
        self._prune()
        return self._public(session)

    def _attach(self, session, timeout=1.0):
        if self._closed:
            return
        if session.state == "stopped":
            return
        if session.transport in {"qr", "lan_qr"}:
            return
        with session.attach_lock:
            if session.stream is not None:
                health = session.stream.health()
                if health.get("connected"):
                    return
            try:
                if session.forward_port is None:
                    session.forward_port = self.adb.forward(
                        session.serial, self.config.agent_socket
                    )
                stream = self.stream_factory(
                    session.forward_port, session.token, session.session_id,
                    queue_size=self.config.stream_queue,
                )
                hello = stream.open(timeout=timeout)
            except (ADBError, StreamError, OSError) as exc:
                session.last_error = str(exc)[:240]
                session.state = (
                    "awaiting_consent" if session.state == "awaiting_consent"
                    else "interrupted"
                )
                return
            if session.stream is not None:
                try:
                    session.stream.close()
                except StreamError:
                    pass
            session.stream = stream
            session.state = "streaming"
            session.last_error = ""
            self._apply_hello_identity(session, hello)
            session.generation_seen = stream.generation
            if session.stream_started_at:
                session.reconnects += 1
            else:
                session.stream_started_at = _iso_now()
            self._record(
                "stream_started", {"actor": session.actor, "role": session.role},
                "completed", target_id=session.session_id,
                width=hello.get("width"), height=hello.get("height"),
                codec=hello.get("codec"), reconnects=session.reconnects,
            )

    def stop(self, identity, session_id, *, reason="technician_stopped",
             keep=False):
        self._enabled()
        session = self._session(session_id)
        self._owned(identity, session)
        self._finalize_recording(
            session, {"actor": session.actor, "role": session.role},
            reason=reason, best_effort=True,
        )
        self._close_lan_listener(session)
        self.enrollment.invalidate_session(session.session_id)
        self.browser_pairing.invalidate_session(session.session_id)
        try:
            if session.stream is not None:
                session.stream.close()
        except StreamError:
            pass
        session.stream = None
        if session.forward_port is not None:
            try:
                self.adb.remove_forward(session.serial, session.forward_port)
            except ADBError:
                pass
            session.forward_port = None
        try:
            if session.agent_installed:
                self.adb.force_stop(session.serial, self.config.agent_package)
        except ADBError:
            pass
        if session.rotation_settings:
            try:
                self.adb.restore_rotation_settings(
                    session.serial, session.rotation_settings
                )
            except ADBError:
                pass
            session.rotation_settings = {}
        session.state = "stopped"
        session.ended_at = _iso_now()
        session.end_reason = str(reason)[:120]
        self._record(
            "session_stopped", identity, "completed",
            target_id=session.session_id, reason=session.end_reason,
        )
        payload = self._public(session)
        if not keep:
            with self._lock:
                self._sessions.pop(session.session_id, None)
        return payload

    def disconnect(self, identity, session_id):
        return self.stop(identity, session_id, reason="technician_disconnect")

    def abort(self, identity, session_id, reason):
        return self.stop(identity, session_id, reason=reason or "aborted")

    # ------------------------------------------------------------------ input
    def input(self, identity, session_id, command):
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if session.stream is None or not session.stream.health().get("streaming"):
            raise SessionStateError(
                "remote input needs an active live stream; start mirroring first"
            )
        kind = str((command or {}).get("kind") or "")
        if kind not in INPUT_KINDS:
            raise InputRejected("unsupported input command")
        seq = self._sequence(command, session)
        self._rate_limit(session, identity)
        session.last_used = time.monotonic()
        geometry = self._frame_geometry(session)
        generation = session.stream.health().get("generation", 0)
        try:
            detail = self._dispatch_input(session, kind, command, geometry,
                                          generation)
        except (MappingError, ADBCommandError, ADBError) as exc:
            session.last_input_error = str(exc)[:200]
            session.last_input = {
                "kind": kind, "seq": seq, "accepted": False,
                "reason": session.last_input_error, "at": _iso_now(),
            }
            self._record(
                "input", identity, "rejected",
                target_id=session.session_id, kind=kind, seq=seq,
                reason=session.last_input_error,
            )
            raise InputRejected(session.last_input_error) from exc
        session.last_seq = seq
        session.input_count += 1
        session.last_input = {
            "kind": kind, "seq": seq, "accepted": True,
            "confirmed_by": "adb_input_exit_status", "at": _iso_now(),
        }
        session.last_input_error = ""
        self._record(
            "input", identity, "accepted",
            target_id=session.session_id, kind=kind, seq=seq,
            detail=detail,
        )
        return {
            "accepted": True,
            "confirmed_by": "adb_input_exit_status",
            "kind": kind,
            "seq": seq,
            "at": session.last_input["at"],
            "detail": detail,
        }

    def _sequence(self, command, session):
        value = command.get("seq")
        try:
            seq = int(value)
        except (TypeError, ValueError) as exc:
            raise InputRejected("input sequence number is required") from exc
        if seq <= session.last_seq:
            raise InputRejected(
                "duplicate or out-of-order input was rejected"
            )
        return seq

    def _rate_limit(self, session, identity):
        now = time.monotonic()
        while session.rate and now - session.rate[0] > 1.0:
            session.rate.popleft()
        if len(session.rate) >= self.config.input_per_second:
            self._record(
                "input", identity, "blocked",
                target_id=session.session_id, reason="input_rate_limit",
            )
            raise InputRejected("input rate limit exceeded; slow down")
        session.rate.append(now)

    def _dispatch_input(self, session, kind, command, geometry, generation):
        if kind in {"tap", "longpress"}:
            x, y = self._point(command, geometry, generation)
            if kind == "tap":
                self.adb.tap(session.serial, x, y)
                return "tap"
            duration = self._duration(command, 400, 2000)
            self.adb.swipe(session.serial, x, y, x, y, duration)
            return f"longpress {duration}ms"
        if kind == "swipe":
            x1, y1 = self._point(command, geometry, generation)
            x2, y2 = self._point(command, geometry, generation, prefix="to_")
            duration = self._duration(command, 50, 5000)
            self.adb.swipe(session.serial, x1, y1, x2, y2, duration)
            return f"swipe {duration}ms"
        if kind == "scroll":
            direction = str(command.get("direction") or "up")
            return self._scroll(session, geometry, direction)
        if kind == "key":
            key = str(command.get("key") or "").lower()
            code = KEY_CODES.get(key)
            if not code:
                raise InputRejected("that key is not supported")
            self.adb.keyevent(session.serial, code)
            return key
        if kind == "text":
            value = str(command.get("text") or "")
            if not SAFE_TEXT.match(value) or len(value) > self.config.max_text_length:
                raise InputRejected(
                    "text entry supports printable ASCII only; unicode text "
                    "is not available through the standard Android input tool"
                )
            self.adb.text(session.serial, value)
            return f"text length {len(value)}"
        if kind == "rotate":
            return self._rotate(session, command)
        if kind == "power":
            if command.get("confirm") is not True:
                raise InputRejected(
                    "power-button simulation requires explicit confirmation"
                )
            self.adb.keyevent(session.serial, KEY_CODES["power"])
            return "power (confirmed)"
        raise InputRejected("unsupported input command")

    def _point(self, command, geometry, generation, prefix=""):
        nx = command.get(prefix + "x")
        ny = command.get(prefix + "y")
        return normalized_point(
            nx, ny, geometry,
            stream_generation=command.get("generation", generation),
            current_generation=generation,
        )

    @staticmethod
    def _duration(command, low, high):
        try:
            value = int(command.get("duration_ms") or low)
        except (TypeError, ValueError) as exc:
            raise InputRejected("duration must be an integer") from exc
        return max(low, min(high, value))

    def _scroll(self, session, geometry, direction):
        if direction not in {"up", "down", "left", "right"}:
            raise InputRejected("scroll direction must be up, down, left or right")
        width, height = geometry.panel_width, geometry.panel_height
        if direction in {"up", "down"}:
            start_y = int(height * 0.7) if direction == "up" else int(height * 0.3)
            end_y = int(height * 0.3) if direction == "up" else int(height * 0.7)
            self.adb.swipe(
                session.serial, width // 2, start_y, width // 2, end_y, 300
            )
        else:
            start_x = int(width * 0.7) if direction == "left" else int(width * 0.3)
            end_x = int(width * 0.3) if direction == "left" else int(width * 0.7)
            self.adb.swipe(
                session.serial, start_x, height // 2, end_x, height // 2, 300
            )
        return f"scroll {direction}"

    def _rotate(self, session, command):
        try:
            rotation = int(command.get("rotation"))
        except (TypeError, ValueError) as exc:
            raise InputRejected("rotation must be 0, 1, 2 or 3") from exc
        if rotation not in (0, 1, 2, 3):
            raise InputRejected("rotation must be 0, 1, 2 or 3")
        self.adb.rotate(session.serial, rotation)
        session.device["rotation"] = rotation
        if session.stream is not None:
            try:
                session.stream.request_keyframe()
            except StreamError:
                pass
        return f"rotation {rotation}"

    # ------------------------------------------------------- screenshot/record
    def screenshot(self, identity, session_id, *, case_reference=None,
                   diagnostic_session_id=None):
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        resolved = self._owned(identity, session)
        case_reference = validate_case_reference(
            case_reference if case_reference is not None
            else session.case_reference
        )
        diagnostic_id = self._diagnostic_id(
            diagnostic_session_id if diagnostic_session_id is not None
            else session.diagnostic_session_id
        )
        if session.state not in {"connected", "streaming", "interrupted"}:
            raise SessionStateError("the session is not active")
        try:
            data = self.adb.screenshot(
                session.serial, max_bytes=self.config.screenshot_max_bytes
            )
        except ADBError as exc:
            self._record(
                "screenshot", identity, "failed",
                target_id=session.session_id, reason=type(exc).__name__,
            )
            raise RemoteWorkstationError(str(exc)) from exc
        stream_active = bool(
            session.stream and session.stream.health().get("streaming")
        )
        try:
            record = self.evidence_store.save(
                session_id=session.session_id,
                data=data,
                kind="screenshot",
                media_type="image/png",
                extension="png",
                device=self._device_public(session),
                actor=resolved["actor"],
                source="connected_device",
                capture_method="adb exec-out screencap -p",
                case_reference=case_reference,
                stream_active=stream_active,
                diagnostic_session_id=diagnostic_id,
            )
        except EvidenceError as exc:
            raise RemoteWorkstationError(str(exc)) from exc
        self._link_observation(
            diagnostic_id, resolved["actor"],
            f"Remote screenshot {record['evidence_id']} captured via "
            f"ADB screencap from {session.device.get('model') or 'connected device'} "
            f"(sha256 {record['sha256'][:16]}...). Screen observation only; "
            "not a hardware diagnosis.",
        )
        self._record(
            "screenshot", identity, "completed",
            target_id=session.session_id, evidence_ref=record["evidence_id"],
            sha256=record["sha256"], stream_active=stream_active,
            case_reference=case_reference or "",
        )
        return record

    def record_start(self, identity, session_id):
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if session.stream is None or not session.stream.health().get("streaming"):
            raise SessionStateError(
                "recording needs the active live stream so consent is provable"
            )
        if session.recording is not None:
            raise SessionStateError("a recording is already running")
        geometry = self._frame_geometry(session)
        width = max(2, geometry.frame_width - (geometry.frame_width % 2))
        height = max(2, geometry.frame_height - (geometry.frame_height % 2))
        remote_path = f"/sdcard/penrose24_{session.session_id}.mp4"
        bitrate = self.config.default_bitrate
        try:
            process = self.adb.start_screenrecord(
                session.serial,
                remote_path,
                size=f"{width}x{height}",
                bitrate=bitrate,
                time_limit=self.config.recording_time_limit,
            )
        except ADBError as exc:
            self._record(
                "record_start", identity, "failed",
                target_id=session.session_id, reason=type(exc).__name__,
            )
            raise RemoteWorkstationError(str(exc)) from exc
        session.recording = RecordingState(
            remote_path=remote_path,
            started_at=_iso_now(),
            started_monotonic=time.monotonic(),
            size=f"{width}x{height}",
            bitrate=bitrate,
            process=process,
        )
        self._record(
            "record_start", identity, "started",
            target_id=session.session_id, size=f"{width}x{height}",
            bitrate=bitrate,
        )
        return {
            "recording": True,
            "started_at": session.recording.started_at,
            "size": session.recording.size,
            "bitrate": bitrate,
            "time_limit_seconds": self.config.recording_time_limit,
            "source": "adb shell screenrecord",
        }

    def record_stop(self, identity, session_id):
        self._enabled()
        self._require(identity, CONTROL_PERMISSION)
        session = self._session(session_id)
        resolved = self._owned(identity, session)
        if session.recording is None:
            raise SessionStateError("no recording is running for this session")
        record = self._finalize_recording(
            session, resolved, reason="technician_stop", best_effort=False,
        )
        return record

    def _finalize_recording(self, session, identity, *, reason, best_effort):
        recording = session.recording
        if recording is None:
            return None
        session.recording = None
        duration = round(time.monotonic() - recording.started_monotonic, 1)
        stopped = False
        try:
            stopped = self.adb.stop_screenrecord(
                session.serial, recording.remote_path
            )
        except ADBError:
            stopped = False
        process = recording.process
        if process is not None:
            try:
                process.wait(timeout=8)
            except Exception:  # noqa: BLE001, S110 - local handle, not device state
                pass
        local = self.config.evidence_dir / f"{session.session_id}-recording.mp4"
        pulled = False
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                self.adb.pull(session.serial, recording.remote_path, local)
                pulled = True
                break
            except ADBError:
                if best_effort:
                    time.sleep(0.5)
                    continue
                time.sleep(0.5)
        if not pulled or not is_mp4(local):
            self._record(
                "record_stop", identity, "failed",
                target_id=session.session_id, reason="recording_not_pulled",
                duration_seconds=duration,
            )
            if best_effort:
                return None
            raise RemoteWorkstationError(
                "the device recording could not be retrieved as a valid MP4"
            )
        data = local.read_bytes()
        local.unlink(missing_ok=True)
        try:
            self.adb.remove_file(session.serial, recording.remote_path)
        except ADBError:
            pass
        stream_active = bool(
            session.stream and session.stream.health().get("streaming")
        )
        try:
            record = self.evidence_store.save(
                session_id=session.session_id,
                data=data,
                kind="recording",
                media_type="video/mp4",
                extension="mp4",
                device=self._device_public(session),
                actor=identity["actor"],
                source="connected_device",
                capture_method="adb shell screenrecord (device-native MP4)",
                case_reference=session.case_reference,
                duration_seconds=duration,
                stream_active=stream_active,
                diagnostic_session_id=session.diagnostic_session_id,
                extra={
                    "recording": {
                        "requested_size": recording.size,
                        "requested_bitrate": recording.bitrate,
                        "stopped_cleanly": bool(stopped),
                        "end_reason": reason,
                    },
                },
            )
        except (EvidenceError, OSError) as exc:
            self._record(
                "record_stop", identity, "failed",
                target_id=session.session_id, reason=type(exc).__name__,
            )
            if best_effort:
                return None
            raise RemoteWorkstationError(str(exc)) from exc
        self._link_observation(
            session.diagnostic_session_id, identity["actor"],
            f"Remote recording {record['evidence_id']} captured with screenrecord "
            f"({duration}s) from {session.device.get('model') or 'connected device'}"
            f" (sha256 {record['sha256'][:16]}...). Screen observation only; "
            "not a hardware diagnosis.",
        )
        self._record(
            "record_stop", identity, "completed",
            target_id=session.session_id, evidence_ref=record["evidence_id"],
            duration_seconds=duration, stopped_cleanly=bool(stopped),
        )
        return record

    def _link_observation(self, diagnostic_id, actor, text):
        if not diagnostic_id or self.diagnostics is None:
            return
        try:
            self.diagnostics.add_observation(
                diagnostic_id, text, kind="observation", author=actor
            )
        except (ValueError, AttributeError):
            # Evidence remains valid even when the diagnostic session is gone.
            pass

    # ------------------------------------------------------------- live views
    def issue_stream_ticket(self, identity, session_id):
        """Issue a single-use, short-lived ticket for the browser WebSocket.

        WebSocket clients cannot set an Authorization header. Instead of
        putting a durable token in the URL (and therefore in request logs), the
        authenticated client exchanges its session for a 60 second ticket that
        is consumed by the first successful upgrade.
        """
        self._require(identity, VIEW_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        health = session.stream.health() if session.stream else {}
        if not health.get("streaming"):
            raise SessionStateError("the live stream is not available yet")
        now = time.monotonic()
        with self._lock:
            for key in [
                key for key, item in session.tickets.items()
                if item.get("expires", 0) <= now
            ]:
                session.tickets.pop(key, None)
            ticket = secrets.token_urlsafe(24)
            session.tickets[ticket] = {
                "kind": "stream",
                "expires": now + 60,
            }
        self._record(
            "stream_ticket", identity, "completed", target_id=session.session_id,
        )
        return {
            "session_id": session.session_id,
            "ticket": ticket,
            "expires_in": 60,
            "single_use": True,
        }

    def redeem_stream_ticket(self, ticket):
        value = str(ticket or "")
        if len(value) < 16:
            raise SessionOwnershipError("stream ticket was not valid")
        now = time.monotonic()
        with self._lock:
            for session in self._sessions.values():
                item = session.tickets.get(value)
                if item is None:
                    continue
                if item.get("kind") != "stream":
                    continue
                session.tickets.pop(value, None)
                if item.get("expires", 0) <= now:
                    raise SessionOwnershipError("stream ticket has expired")
                if session.stream is None or not session.stream.health().get(
                    "streaming"
                ):
                    raise SessionStateError(
                        "the live stream stopped before the viewer connected"
                    )
                self._record(
                    "stream_open", {"actor": session.actor, "role": session.role},
                    "completed", target_id=session.session_id,
                )
                return session, session.stream
        raise SessionOwnershipError("stream ticket was not recognised")

    def live_stream(self, identity, session_id, session_token):
        """Authorize a browser stream consumer for one owned session."""
        self._require(identity, VIEW_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if not secrets.compare_digest(session.token, str(session_token or "")):
            raise SessionOwnershipError(
                "the stream token did not match this session"
            )
        if session.stream is None or not session.stream.health().get(
            "streaming"
        ):
            raise SessionStateError(
                "the live stream is not available yet; start mirroring first"
            )
        return session, session.stream

    def live_snapshot(self, identity, session_id, *, session_token):
        """Return one fresh PNG for the documented no-WebCodecs fallback.

        Fallback frames are deliberately *not* written to evidence storage:
        at low frame rates they are transient previews, and only explicit
        technician captures belong in the case evidence trail.
        """
        self._require(identity, VIEW_PERMISSION)
        session = self._session(session_id)
        self._owned(identity, session)
        if not secrets.compare_digest(session.token, str(session_token or "")):
            raise SessionOwnershipError(
                "the stream token did not match this session"
            )
        if session.state not in {"streaming", "interrupted"}:
            raise SessionStateError(
                "the live fallback is only available during an active session"
            )
        now = time.monotonic()
        while session.snapshot_times and now - session.snapshot_times[0] > 1.0:
            session.snapshot_times.popleft()
        if len(session.snapshot_times) >= 2:
            raise InputRejected(
                "fallback previews are limited to two frames per second"
            )
        session.snapshot_times.append(now)
        try:
            data = self.adb.screenshot(
                session.serial, max_bytes=self.config.screenshot_max_bytes
            )
        except ADBError as exc:
            raise RemoteWorkstationError(str(exc)) from exc
        import base64

        from .adb import png_size

        width, height = png_size(data)
        session.last_used = now
        return {
            "session_id": session.session_id,
            "generation": session.stream.health().get("generation", 0)
            if session.stream else 0,
            "width": width,
            "height": height,
            "rotation": self._frame_geometry(session).rotation,
            "encoding": "png",
            "data": base64.b64encode(data).decode("ascii"),
            "saved_as_evidence": False,
            "fallback": "still_frames",
        }

    # ---------------------------------------------------------------- evidence
    def evidence(self, identity, *, session_id=None, limit=50):
        self._enabled()
        resolved = self._require(identity, VIEW_PERMISSION)
        rows = self.evidence_store.list(session_id=session_id, limit=limit)
        if resolved["role"] != "administrator":
            rows = [
                item for item in rows
                if str(item.get("operator") or "") == resolved["actor"]
            ]
        return {"evidence": rows, "count": len(rows)}

    def evidence_file(self, identity, evidence_id):
        self._enabled()
        resolved = self._require(identity, VIEW_PERMISSION)
        path, record = self.evidence_store.file_for(evidence_id)
        if (
            resolved["role"] != "administrator"
            and str(record.get("operator") or "") != resolved["actor"]
        ):
            raise SessionOwnershipError("evidence belongs to another operator")
        return path, record

    # --------------------------------------------------------------- lifecycle
    def _prune(self):
        now = time.monotonic()
        with self._lock:
            expired = []
            for session in list(self._sessions.values()):
                if session.state not in {"streaming", "connected", "awaiting_device", "awaiting_consent",
                                          "starting", "interrupted"}:
                    if session.ended_at is None:
                        continue
                    expired.append(session.session_id)
                    continue
                if (
                    session.state in {"streaming", "connected", "awaiting_device"}
                    and now - session.last_used > self.config.idle_timeout
                ):
                    expired.append(session.session_id)
            for session_id in expired:
                session = self._sessions.get(session_id)
                if session is None:
                    continue
                if session.state in {"streaming", "connected", "awaiting_device", "awaiting_consent",
                                     "starting", "interrupted"}:
                    self.stop(
                        {"actor": session.actor, "role": session.role},
                        session_id, reason="idle_timeout", keep=False,
                    )
                else:
                    self._sessions.pop(session_id, None)

    def close_all(self):
        self._closed = True
        with self._lock:
            session_ids = list(self._sessions)
        for session_id in session_ids:
            session = self._sessions.get(session_id)
            if session is None:
                continue
            try:
                self.stop(
                    {"actor": session.actor, "role": session.role},
                    session_id, reason="server_shutdown", keep=True,
                )
            except Exception:  # noqa: BLE001, S110 - shutdown must continue
                pass


__all__ = [
    "CONTROL_PERMISSION",
    "VIEW_PERMISSION",
    "InputRejected",
    "RemoteSession",
    "RemoteWorkstationError",
    "RemoteWorkstationService",
    "SessionNotFound",
    "SessionOwnershipError",
    "SessionStateError",
]
