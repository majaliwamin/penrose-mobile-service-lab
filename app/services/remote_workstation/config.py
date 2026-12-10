"""Process-local configuration for the Phase 24 remote workstation.

Every capability is gated by ``PENROSE_PHASE24_REMOTE_WORKSTATION`` which is
off unless the operator opts in for the current process. Nothing here starts a
device action, opens a socket or installs an agent.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from app.core.config import data_dir

FEATURE_FLAG = "PENROSE_PHASE24_REMOTE_WORKSTATION"
ADB_PATH_ENV = "PENROSE_REMOTE_ADB_PATH"
APK_PATH_ENV = "PENROSE_REMOTE_AGENT_APK"

AGENT_PACKAGE = "lab.penrose.remoteagent"
AGENT_ACTIVITY = "lab.penrose.remoteagent.MainActivity"
AGENT_SOCKET = "penrose24_capture"
AGENT_PROTOCOL = "penrose-mirror/1"

TRUTHY = {"1", "true", "yes", "on"}


def _truthy(value) -> bool:
    return str(value or "").strip().lower() in TRUTHY


def _bounded_int(environ, name, default, *, low, high):
    raw = environ.get(name)
    if raw in (None, ""):
        return default
    try:
        value = int(str(raw).strip())
    except (TypeError, ValueError):
        return default
    return max(low, min(high, value))


@dataclass(frozen=True)
class RemoteWorkstationConfig:
    """Immutable, validated limits for one server process."""

    enabled: bool = False
    adb_path: str | None = None
    agent_package: str = AGENT_PACKAGE
    agent_activity: str = AGENT_ACTIVITY
    agent_socket: str = AGENT_SOCKET
    protocol: str = AGENT_PROTOCOL
    apk_path: Path | None = None
    evidence_root: Path | None = None
    max_sessions: int = 2
    input_per_second: int = 20
    max_text_length: int = 200
    handshake_timeout: float = 25.0
    agent_ready_timeout: float = 40.0
    idle_timeout: float = 900.0
    screenshot_max_bytes: int = 16 * 1024 * 1024
    recording_time_limit: int = 180
    default_bitrate: int = 4_000_000
    default_fps: int = 30
    max_dimension: int = 2_400
    stream_queue: int = 8
    extras: dict = field(default_factory=dict)

    @property
    def feature_available(self) -> bool:
        return bool(self.enabled)

    def require_enabled(self):
        if not self.enabled:
            raise RemoteFeatureDisabled(
                "Phase 24 remote workstation is disabled. Set "
                f"{FEATURE_FLAG}=1 and restart the server to opt in."
            )

    @property
    def evidence_dir(self) -> Path:
        root = self.evidence_root or (data_dir() / "remote_workstation")
        path = Path(root)
        path.mkdir(parents=True, exist_ok=True)
        return path

    @classmethod
    def load(cls, environ=None, *, root=None) -> RemoteWorkstationConfig:
        environ = dict(os.environ if environ is None else environ)
        apk = environ.get(APK_PATH_ENV) or None
        if not apk and root is not None:
            candidate = Path(root) / "android" / "penrose-agent" / "build" / (
                "penrose-agent.apk"
            )
            apk = str(candidate)
        return cls(
            enabled=_truthy(environ.get(FEATURE_FLAG)),
            adb_path=(environ.get(ADB_PATH_ENV) or None),
            apk_path=Path(apk) if apk else None,
            max_sessions=_bounded_int(
                environ, "PENROSE_REMOTE_MAX_SESSIONS", 2, low=1, high=4
            ),
            input_per_second=_bounded_int(
                environ, "PENROSE_REMOTE_INPUT_PER_SECOND", 20, low=1, high=60
            ),
            default_bitrate=_bounded_int(
                environ, "PENROSE_REMOTE_BITRATE", 4_000_000,
                low=500_000, high=20_000_000,
            ),
            default_fps=_bounded_int(
                environ, "PENROSE_REMOTE_FPS", 30, low=5, high=60
            ),
        )


class RemoteFeatureDisabled(RuntimeError):
    """The feature flag is off for this process."""
