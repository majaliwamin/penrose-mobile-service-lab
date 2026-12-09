"""Read-only raw USB boot-mode identification for dead-phone triage.

Only USB descriptors are read. The scanner does not claim interfaces, detach
kernel drivers, send control/bulk transfers, read serial strings, or alter devices.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any

USB_MODES = {
    (0x05C6, 0x9008): ("Qualcomm", "EDL (QDLoader 9008)", "Qualcomm emergency download interface detected."),
    (0x05C6, 0x900E): ("Qualcomm", "Diagnostic", "Qualcomm diagnostic interface detected."),
    (0x05C6, 0x9091): ("Qualcomm", "Diagnostic", "Qualcomm diagnostic interface detected."),
    (0x0E8D, 0x0003): ("MediaTek", "BROM", "MediaTek Boot ROM interface detected."),
    (0x0E8D, 0x2000): ("MediaTek", "Preloader", "MediaTek preloader interface detected; it may enumerate briefly."),
    (0x0E8D, 0x2001): ("MediaTek", "Preloader VCOM", "MediaTek preloader VCOM interface detected."),
    (0x05AC, 0x1227): ("Apple", "DFU", "Apple DFU interface detected."),
    (0x05AC, 0x1281): ("Apple", "Recovery", "Apple recovery interface detected."),
    (0x05AC, 0x1222): ("Apple", "DFU (legacy)", "Legacy Apple DFU interface detected."),
    (0x04E8, 0x685D): ("Samsung", "Download mode", "Samsung download interface detected; exact model is not established."),
    (0x1782, 0x4D00): ("Unisoc/Spreadtrum", "Boot mode", "Unisoc/Spreadtrum boot interface detected."),
    (0x12D1, 0x3609): ("HiSilicon", "USB download", "HiSilicon USB download interface detected."),
}
APPLE_VID = 0x05AC
APPLE_NORMAL_PIDS = range(0x12A0, 0x12B0)


@dataclass(frozen=True)
class RawUSBDevice:
    channel: str
    state: str
    brand: str
    vendor_id: str
    product_id: str
    bus: int | None
    address: int | None
    hint: str
    identity_confidence: str = "mode_only"


def _device_row(dev: Any) -> RawUSBDevice | None:
    try:
        vid, pid = int(dev.idVendor), int(dev.idProduct)
    except (AttributeError, TypeError, ValueError):
        return None
    info = USB_MODES.get((vid, pid))
    if info:
        brand, mode, hint = info
    elif vid == APPLE_VID and pid in APPLE_NORMAL_PIDS:
        brand, mode, hint = "Apple", "Normal mode", "Apple USB device detected; this is not a DFU or recovery diagnosis."
    else:
        return None
    # Bus/address are transient USB topology details, not a device serial number.
    return RawUSBDevice(
        channel="raw_usb", state=mode, brand=brand,
        vendor_id=f"{vid:04X}", product_id=f"{pid:04X}",
        bus=getattr(dev, "bus", None), address=getattr(dev, "address", None),
        hint=hint,
    )


def scan_raw_usb(*, finder=None) -> dict:
    """Enumerate allowlisted USB VID/PID descriptors without USB I/O transfers."""
    if finder is None:
        try:
            import usb.core
        except ImportError:
            return {
                "status": "unavailable", "backend": "pyusb",
                "devices": [], "errors": [],
                "detail": "PyUSB is not installed; install the optional instruments extra to enable raw USB enumeration.",
            }
        finder = usb.core.find
    try:
        found = finder(find_all=True)
        devices = []
        for dev in (found or []):
            row = _device_row(dev)
            if row is not None:
                devices.append(asdict(row))
        return {
            "status": "completed", "backend": "pyusb",
            "devices": devices, "errors": [],
            "detail": "USB descriptors enumerated; no device interfaces were claimed and no data transfers were sent.",
        }
    except (OSError, usb.core.USBError) as exc:  # backend errors, permissions, hot-unplug.
        return {
            "status": "error", "backend": "pyusb",
            "devices": [], "errors": [type(exc).__name__],
            "detail": "Raw USB enumeration failed. Check host USB backend, permissions and device connection.",
        }


__all__ = ["APPLE_NORMAL_PIDS", "USB_MODES", "RawUSBDevice", "scan_raw_usb"]
