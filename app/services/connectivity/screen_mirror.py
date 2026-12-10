"""Controlled local scrcpy screen mirroring for authorised Android devices.

The API launches a native scrcpy window on the same computer as Penrose.
It never streams a fabricated frame or accepts arbitrary command arguments.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import threading
import time
from pathlib import Path


class ScreenMirrorError(ValueError):
    """A requested screen-mirroring operation cannot safely proceed."""


class ScreenMirrorService:
    def __init__(self, connectivity, *, popen=None, which=None, environ=None):
        self.connectivity = connectivity
        self._popen = popen or subprocess.Popen
        self._which = which or shutil.which
        self._environ = environ if environ is not None else os.environ
        self._lock = threading.RLock()
        self._process = None
        self._device_id = None
        self._mode = None
        self._started_at = None

    def _scrcpy_path(self):
        configured = str(self._environ.get("PENROSE_SCRCPY_PATH", "")).strip()
        if configured:
            path = Path(configured).expanduser()
            if path.is_file():
                return str(path)
            raise ScreenMirrorError("Configured scrcpy executable is not a file.")
        path = self._which("scrcpy")
        if not path:
            raise ScreenMirrorError(
                "scrcpy is not installed or is not on PATH. Install the official scrcpy release and restart Penrose."
            )
        return path

    def _authorised_device(self, serial, mode):
        if not isinstance(serial, str) or not serial.strip() or len(serial) > 256:
            raise ScreenMirrorError("Select a connected device from the latest discovery list.")
        if any(ord(char) < 32 for char in serial):
            raise ScreenMirrorError("Device identifier contains invalid characters.")
        allowed_transport = "usb_adb" if mode == "usb" else "wifi_adb"
        if mode not in {"usb", "wireless"}:
            raise ScreenMirrorError("mode must be usb or wireless.")
        now = time.time()
        for endpoint in self.connectivity.endpoints.values():
            if endpoint.serial != serial or endpoint.transport != allowed_transport:
                continue
            if endpoint.connection_state not in {"authorized", "connected", "device"}:
                raise ScreenMirrorError("Device is not authorised for ADB screen mirroring.")
            try:
                from datetime import datetime
                observed = datetime.fromisoformat(endpoint.last_seen).timestamp()
            except (TypeError, ValueError, OverflowError):
                continue
            if now - observed > 90:
                raise ScreenMirrorError("Device discovery is stale. Refresh connectivity and try again.")
            return endpoint
        raise ScreenMirrorError(
            "The selected device is not present in the latest authorised USB or wireless ADB discovery."
        )

    def status(self):
        with self._lock:
            running = self._process is not None and self._process.poll() is None
            if not running:
                self._process = None
                self._device_id = None
                self._mode = None
                self._started_at = None
            return {
                "status": "running" if running else "stopped",
                "mode": self._mode,
                "device_id": self._device_id,
                "started_at": self._started_at,
                "presentation": "native_scrcpy_window_on_penrose_host",
                "video_stream_embedded_in_browser": False,
            }

    def start(self, identity, *, serial, mode, allow_control=False):
        self.connectivity.require_view(identity)
        self.connectivity.rbac.require(identity.get("role", "technician"), "diagnostics.run")
        endpoint = self._authorised_device(serial, mode)
        executable = self._scrcpy_path()
        with self._lock:
            if self._process is not None and self._process.poll() is None:
                if self._device_id == endpoint.device_id and self._mode == mode:
                    return {**self.status(), "already_running": True}
                raise ScreenMirrorError("Stop the current mirror before selecting another device.")
            args = [executable, "--serial", serial, "--window-title",
                    "Penrose Live Device Screen", "--no-audio"]
            if not allow_control:
                args.append("--no-control")
            try:
                process = self._popen(
                    args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, shell=False, close_fds=True,
                )
            except OSError as exc:
                raise ScreenMirrorError(f"Could not launch scrcpy: {type(exc).__name__}.") from exc
            self._process = process
            self._device_id = endpoint.device_id
            self._mode = mode
            from datetime import datetime, timezone
            self._started_at = datetime.now(timezone.utc).isoformat()
            self.connectivity._record(
                "screen_mirror_start", identity, "started",
                target_id=endpoint.device_id, transport=mode,
                control_enabled=bool(allow_control),
            )
            return {**self.status(), "already_running": False}

    def shutdown(self):
        """Best-effort cleanup when the Penrose API process exits."""
        with self._lock:
            process = self._process
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
            self._process = None
            self._device_id = None
            self._mode = None
            self._started_at = None

    def stop(self, identity):
        self.connectivity.require_view(identity)
        self.connectivity.rbac.require(identity.get("role", "technician"), "diagnostics.run")
        with self._lock:
            process = self._process
            if process is None or process.poll() is not None:
                self._process = None
                return self.status()
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=2)
            self.connectivity._record(
                "screen_mirror_stop", identity, "stopped",
                target_id=self._device_id or "",
            )
            self._process = None
            self._device_id = None
            self._mode = None
            self._started_at = None
            return self.status()
