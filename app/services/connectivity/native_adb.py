"""Penrose-owned ADB protocol adapter backed by an in-process Python client.

This removes the adb executable from the runtime path for USB sessions. The
adapter is deliberately narrow: callers provide an already-authorized device
serial and an existing signer; it never generates, exports or logs ADB keys.
Wireless TLS pairing is not implemented by this adapter.
"""
from __future__ import annotations

import logging
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from io import BytesIO


_LOGGER = logging.getLogger(__name__)


class NativeADBUnavailable(RuntimeError):
    """The optional in-process ADB protocol dependency is unavailable."""


class NativeADBConnectionError(RuntimeError):
    """A native ADB connection could not be established."""


@dataclass
class NativeADBResult:
    success: bool
    transport: str
    detail: str
    device: object | None = None


class NativeADBTransport:
    """Own an in-process ADB connection without spawning adb.exe/adb."""

    def __init__(self, *, usb_device_factory: Callable | None = None):
        self._usb_device_factory = usb_device_factory
        self._device = None
        self._serial = None

    @staticmethod
    def _load_usb_factory():
        try:
            from adb_shell.adb_device import AdbDeviceUsb
        except (ImportError, OSError) as exc:
            raise NativeADBUnavailable(
                "Install Penrose's optional native-adb extra to enable in-process USB ADB."
            ) from exc
        return AdbDeviceUsb

    @property
    def connected(self) -> bool:
        return self._device is not None

    def connect_usb(self, serial: str, *, rsa_keys: Iterable, timeout_s: float = 10.0):
        """Connect to one USB ADB interface; the Android user must authorize its key."""
        if not isinstance(serial, str) or not serial.strip() or len(serial) > 256:
            raise ValueError("A valid discovered USB ADB serial is required.")
        if self._device is not None:
            raise NativeADBConnectionError("This Penrose transport already owns a connection.")
        if not 1.0 <= float(timeout_s) <= 60.0:
            raise ValueError("timeout_s must be between 1 and 60 seconds.")
        factory = self._usb_device_factory or self._load_usb_factory()
        device = factory(serial=serial.strip(), default_transport_timeout_s=float(timeout_s))
        try:
            connected = device.connect(rsa_keys=list(rsa_keys), auth_timeout_s=min(float(timeout_s), 15.0))
            if connected is False:
                raise ConnectionError("ADB device did not accept the connection.")
        except Exception as exc:  # noqa: BLE001 - redact third-party transport exceptions at the boundary.
            try:
                device.close()
            except OSError as close_exc:
                _LOGGER.debug("Failed ADB handle cleanup (%s).", type(close_exc).__name__)
            raise NativeADBConnectionError(
                f"USB ADB authorization or transport failed ({type(exc).__name__})."
            ) from None
        self._device = device
        self._serial = serial.strip()
        return NativeADBResult(
            success=True,
            transport="usb_adb",
            detail="In-process USB ADB protocol connected; device authorization was accepted.",
        )

    def shell(self, command: str, *, timeout_s: float = 10.0) -> str:
        """Execute a caller-authored command on an already-authorized device.

        This low-level method is internal to Penrose services; API handlers must
        expose only fixed, reviewed diagnostic/server commands, never raw input.
        """
        if self._device is None:
            raise NativeADBConnectionError("No native ADB device is connected.")
        if not isinstance(command, str) or not command.strip() or len(command) > 4096:
            raise ValueError("A non-empty bounded command is required.")
        if not 1.0 <= float(timeout_s) <= 60.0:
            raise ValueError("timeout_s must be between 1 and 60 seconds.")
        try:
            return self._device.shell(command, transport_timeout_s=float(timeout_s))
        except Exception as exc:  # noqa: BLE001 - redact third-party transport exceptions.
            raise NativeADBConnectionError(
                f"Native ADB shell operation failed ({type(exc).__name__})."
            ) from None

    def push_bytes(self, content: bytes, destination: str, *, timeout_s: float = 30.0):
        """Transfer a bounded Penrose-owned payload to a fixed device path."""
        if self._device is None:
            raise NativeADBConnectionError("No native ADB device is connected.")
        if not isinstance(content, bytes) or not content or len(content) > 64 * 1024 * 1024:
            raise ValueError("Payload must be non-empty bytes no larger than 64 MiB.")
        if destination not in {
            "/data/local/tmp/penrose-server.jar",
            "/data/local/tmp/penrose-server.apk",
        }:
            raise ValueError("Destination is not an approved Penrose staging path.")
        if not 1.0 <= float(timeout_s) <= 120.0:
            raise ValueError("timeout_s must be between 1 and 120 seconds.")
        try:
            self._device.push(BytesIO(content), destination, transport_timeout_s=float(timeout_s))
        except Exception as exc:  # noqa: BLE001 - redact third-party transport exceptions.
            raise NativeADBConnectionError(
                f"Native ADB payload transfer failed ({type(exc).__name__})."
            ) from None
        return {"success": True, "bytes_sent": len(content), "destination": destination}

    def close(self):
        device, self._device = self._device, None
        self._serial = None
        if device is not None:
            try:
                device.close()
            except OSError as exc:
                _LOGGER.debug("Native ADB transport close failed (%s).", type(exc).__name__)
                return {"closed": False, "detail": "Transport close reported an error."}
        return {"closed": True, "detail": "Native ADB transport closed."}


__all__ = [
    "NativeADBConnectionError",
    "NativeADBResult",
    "NativeADBTransport",
    "NativeADBUnavailable",
]
