"""Launch Penrose's source-built Android capture server over native ADB.

The caller supplies the APK/DEX ZIP produced by the pinned Android source
build. Penrose verifies its build-manifest digest, stages it on the authorised
phone, launches app_process with fixed view-only options, and opens the
server's localabstract video socket over the in-process ADB transport.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
from dataclasses import dataclass
from typing import Protocol

import logging

_LOGGER = logging.getLogger(__name__)

SERVER_VERSION = "5.0.1"
SERVER_DEVICE_PATH = "/data/local/tmp/penrose-server.jar"
SERVER_LOG_PATH = "/data/local/tmp/penrose-server.log"
SERVER_MAIN_CLASS = "com.genymobile.scrcpy.Server"
SERVER_MAX_BYTES = 64 * 1024 * 1024


class NativeServerLaunchError(RuntimeError):
    """The Penrose Android capture server could not be started safely."""


class NativeADBVideoTransport(Protocol):
    def push_bytes(self, content: bytes, destination: str, *, timeout_s: float = 30.0): ...
    def shell(self, command: str, *, timeout_s: float = 10.0) -> str: ...
    def open_localabstract(self, socket_name: str, *, timeout_s: float = 15.0): ...


@dataclass
class NativeAndroidVideoSession:
    """An active view-only Android server process and its video stream."""

    transport: NativeADBVideoTransport
    process_id: int
    scid: int
    socket_name: str
    stream: object
    device_name: str
    closed: bool = False

    def close(self) -> dict:
        if self.closed:
            return {"closed": True, "already_closed": True}
        self.closed = True
        try:
            self.stream.close()
        finally:
            # PID is generated locally and validated as an integer. No
            # customer-controlled command or argument reaches this shell call.
            self.transport.shell(
                f"kill {self.process_id} >/dev/null 2>&1; "
                f"rm -f {SERVER_LOG_PATH}",
                timeout_s=10.0,
            )
        return {"closed": True, "process_id": self.process_id}


class NativeAndroidServerLauncher:
    """Stage, launch and connect to Penrose's pinned Android capture server."""

    def __init__(self, transport: NativeADBVideoTransport, *, version: str = SERVER_VERSION):
        if not re.fullmatch(r"\d+\.\d+\.\d+", version):
            raise ValueError("A fixed semantic server version is required.")
        self.transport = transport
        self.version = version

    @staticmethod
    def _validate_artifact(payload: bytes, expected_sha256: str) -> None:
        if not isinstance(payload, bytes) or not 1 <= len(payload) <= SERVER_MAX_BYTES:
            raise NativeServerLaunchError("The Android server artifact is empty or exceeds 64 MiB.")
        if not isinstance(expected_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", expected_sha256):
            raise NativeServerLaunchError("A verified lowercase SHA-256 build-manifest digest is required.")
        actual = hashlib.sha256(payload).hexdigest()
        if not hmac.compare_digest(actual, expected_sha256):
            raise NativeServerLaunchError("The Android server artifact does not match its build manifest.")

    @staticmethod
    def _parse_pid(output: str) -> int:
        match = re.search(r"(?:^|\s)([1-9][0-9]{0,8})(?:\s|$)", str(output))
        if not match:
            raise NativeServerLaunchError("Android did not return a valid capture-server process ID.")
        return int(match.group(1))

    def start(
        self,
        artifact: bytes,
        *,
        expected_sha256: str,
        connect_timeout_s: float = 20.0,
        scid: int | None = None,
    ) -> NativeAndroidVideoSession:
        """Start a video-only server and connect to its ADB localabstract socket."""
        self._validate_artifact(artifact, expected_sha256)
        if not 1.0 <= float(connect_timeout_s) <= 120.0:
            raise ValueError("connect_timeout_s must be between 1 and 120 seconds.")
        if scid is None:
            scid = secrets.randbelow((1 << 31) - 1) + 1
        if isinstance(scid, bool) or not isinstance(scid, int) or not 1 <= scid < (1 << 31):
            raise ValueError("scid must be a positive 31-bit session identifier.")

        socket_name = f"scrcpy_{scid:08x}"
        self.transport.push_bytes(
            artifact,
            SERVER_DEVICE_PATH,
            timeout_s=60.0,
        )
        command = (
            f"CLASSPATH={SERVER_DEVICE_PATH} app_process / {SERVER_MAIN_CLASS} "
            f"{self.version} scid={scid:08x} tunnel_forward=true "
            "video=true audio=false control=false "
            "send_dummy_byte=true send_stream_meta=true "
            "send_frame_meta=true send_device_meta=true cleanup=true "
            f"</dev/null >{SERVER_LOG_PATH} 2>&1 & echo $!"
        )
        output = self.transport.shell(command, timeout_s=10.0)
        process_id = self._parse_pid(output)

        try:
            stream = self.transport.open_localabstract(
                socket_name,
                timeout_s=float(connect_timeout_s),
            )
            # The Android server emits one dummy byte immediately after its
            # local socket accepts the video connection. Consume and validate it.
            marker = stream.read(1)
            if marker != b"\x00":
                raise NativeServerLaunchError(
                    "The Android server connected but did not send its expected startup marker."
                )
            device_meta = bytearray()
            while len(device_meta) < 64:
                chunk = stream.read(64 - len(device_meta))
                if not chunk:
                    raise NativeServerLaunchError(
                        "The Android server closed before sending device metadata."
                    )
                device_meta.extend(chunk)
            device_name = bytes(device_meta).split(b"\x00", 1)[0].decode(
                "utf-8", errors="replace"
            )
        except Exception as exc:
            try:
                self.transport.shell(
                    f"kill {process_id} >/dev/null 2>&1; "
                    f"rm -f {SERVER_LOG_PATH}",
                    timeout_s=10.0,
                )
            except Exception as cleanup_error:  # noqa: BLE001 - preserve the original launch failure.
                _LOGGER.warning(
                    "Android capture server cleanup failed (%s).",
                    type(cleanup_error).__name__,
                )
            if isinstance(exc, NativeServerLaunchError):
                raise
            raise NativeServerLaunchError(
                f"Could not establish the Android video socket ({type(exc).__name__})."
            ) from None

        return NativeAndroidVideoSession(
            transport=self.transport,
            process_id=process_id,
            scid=scid,
            socket_name=socket_name,
            stream=stream,
            device_name=device_name,
        )


__all__ = [
    "SERVER_DEVICE_PATH",
    "SERVER_LOG_PATH",
    "SERVER_VERSION",
    "NativeAndroidServerLauncher",
    "NativeAndroidVideoSession",
    "NativeServerLaunchError",
]
