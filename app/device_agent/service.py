"""Read-only device discovery service for the local workstation agent."""

from __future__ import annotations

from app.services.connectivity.usb import USBTransport
from app.services.diagnostics.adapters import SafeCommandRunner


class DeviceAgentService:
    """Expose a narrow read-only view of devices attached to this workstation."""

    def __init__(self, *, transport=None, runner=None):
        if transport is not None and runner is not None:
            raise ValueError("provide transport or runner, not both")
        self.transport = transport or USBTransport(
            SafeCommandRunner(runner) if runner is not None else None
        )

    def capabilities(self) -> dict:
        return {
            "service": "penrose-workstation-device-agent",
            "api_version": "v1",
            "agent_version": "0.1.0",
            "device_discovery": True,
            "transports": ["usb_adb", "wifi_adb", "usb_fastboot"],
            "operations": ["health", "capabilities", "device_discovery"],
            "read_only": True,
            "mutating_operations": False,
            "screen_capture": False,
            "remote_control": False,
        }

    def health(self) -> dict:
        return {
            "status": "ok",
            "service": "penrose-workstation-device-agent",
            "api_version": "v1",
        }

    def discover_devices(self) -> dict:
        """Enumerate locally attached devices without exposing raw serials."""
        devices, errors = self.transport.discover()
        return {
            "devices": [device.to_dict(include_target=False) for device in devices],
            "count": len(devices),
            "errors": list(errors),
            "read_only": True,
        }
