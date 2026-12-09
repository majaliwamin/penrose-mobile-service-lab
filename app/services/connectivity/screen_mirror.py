"""Opt-in, local scrcpy screen mirroring for an already-authorized ADB device.

The service never pairs or connects a device. It launches only a scrcpy child
process after confirming that the selected serial is already in ADB's
`device` state. View-only mode is the default; input control is opt-in.
"""
from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Callable


_SERIAL_RE = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


class ScreenMirrorError(RuntimeError):
    """Raised when a safe screen-mirroring precondition is not met."""


class ScreenMirrorService:
    """Manage at most one scrcpy process launched by this application."""

    def __init__(
        self,
        connectivity,
        *,
        popen: Callable = subprocess.Popen,
        run: Callable = subprocess.run,
        which: Callable = shutil.which,
    ):
        self.connectivity = connectivity
        self._popen = popen
        self._run = run
        self._which = which
        self._process = None
        self._serial = None
        self._allow_control = False

    @staticmethod
    def _masked_target(serial):
        if not serial:
            return ""
        if ":" in serial:
            host, _, port = serial.rpartition(":")
            return f"{host[:3]}…:{port}" if host else f"…:{port}"
        return f"…{serial[-4:]}" if len(serial) > 4 else "device"

    def _executables(self):
        configured_adb = self.connectivity.config.tool_paths().get("adb")
        adb = configured_adb or self._which("adb")
        scrcpy = self._which("scrcpy")
        if not adb:
            raise ScreenMirrorError("ADB was not found. Configure adb.exe or add platform-tools to PATH.")
        if not scrcpy:
            raise ScreenMirrorError("scrcpy was not found. Install scrcpy and add scrcpy.exe to PATH.")
        return str(adb), str(scrcpy)

    def _connected_serials(self, adb):
        try:
            result = self._run(
                [adb, "devices", "-l"],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise ScreenMirrorError("Could not query the existing ADB device list.") from exc
        if result.returncode != 0:
            raise ScreenMirrorError("ADB device discovery failed; refresh connectivity and try again.")
        serials = set()
        for line in (result.stdout or "").splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 2 and fields[1] == "device":
                serials.add(fields[0])
        return serials

    def status(self):
        running = self._process is not None and self._process.poll() is None
        if not running:
            self._process = None
            self._serial = None
            self._allow_control = False
        return {
            "running": running,
            "target": self._masked_target(self._serial) if running else None,
            "mode": ("interactive" if self._allow_control else "view_only") if running else None,
            "control_enabled": bool(running and self._allow_control),
            "surface": "native_scrcpy_window",
        }

    def start(self, serial, *, allow_control=False, identity=None):
        if not isinstance(serial, str) or not _SERIAL_RE.fullmatch(serial):
            raise ScreenMirrorError("Select a valid connected ADB device.")
        if not isinstance(allow_control, bool):
            raise ScreenMirrorError("allow_control must be true or false.")
        current = self.status()
        if current["running"]:
            if self._serial == serial and self._allow_control == allow_control:
                return {**current, "status": "already_running"}
            raise ScreenMirrorError("A screen mirror is already running. Stop it before selecting another device or mode.")

        adb, scrcpy = self._executables()
        if serial not in self._connected_serials(adb):
            raise ScreenMirrorError("The selected device is not currently authorized and connected in ADB.")
        command = [scrcpy, "--serial", serial, "--window-title", "Penrose Mobile Service Lab"]
        if not allow_control:
            command.append("--no-control")
        try:
            process = self._popen(
                command,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                shell=False,
            )
        except OSError as exc:
            raise ScreenMirrorError("scrcpy could not be started. Check its installation and Windows permissions.") from exc
        self._process = process
        self._serial = serial
        self._allow_control = allow_control
        if self.connectivity is not None:
            self.connectivity._record(
                "screen_mirror", identity, "started",
                target_id=self._masked_target(serial),
                mode="interactive" if allow_control else "view_only",
            )
        return {**self.status(), "status": "started"}

    def stop(self, *, identity=None):
        if not self.status()["running"]:
            return {**self.status(), "status": "not_running"}
        process = self._process
        target = self._masked_target(self._serial)
        try:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        except OSError as exc:
            raise ScreenMirrorError("The Penrose-launched scrcpy process could not be stopped.") from exc
        self._process = None
        self._serial = None
        self._allow_control = False
        if self.connectivity is not None:
            self.connectivity._record(
                "screen_mirror", identity, "stopped", target_id=target,
            )
        return {**self.status(), "status": "stopped"}

    def close(self):
        """Stop only the scrcpy child process owned by this service."""
        if not self.status()["running"]:
            return
        process = self._process
        try:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        except OSError:
            # Server shutdown must still release the listener if scrcpy exited
            # between poll and terminate.
            pass
        finally:
            self._process = None
            self._serial = None
            self._allow_control = False
