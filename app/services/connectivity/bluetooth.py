"""Honest Bluetooth transport assessment.

Stock ADB and Fastboot have no Bluetooth diagnostic transport. This module
reports that explicitly instead of presenting unrelated Bluetooth settings as
if they were a supported connection path.
"""

from __future__ import annotations

from .models import TransportAssessment

BLUETOOTH_ASSESSMENT = {
    "transport": "bluetooth",
    "supported": False,
    "status": "unsupported",
    "detail": (
        "Stock ADB and Fastboot do not expose a Bluetooth diagnostic transport. "
        "No Bluetooth pairing, connection or diagnostic action is attempted."
    ),
    "capabilities": {
        "adb_shell": False, "fastboot": False, "diagnostics": False,
        "connect": False, "pair": False,
    },
    "limitations": [
        ("Bluetooth radio state can be observed as a device setting through the existing "
         "connectivity diagnostic module, but that is not a Bluetooth transport."),
        "Do not use this service for Bluetooth-based flashing, pairing or endpoint discovery.",
    ],
}


def assess_bluetooth():
    return TransportAssessment(**BLUETOOTH_ASSESSMENT).to_dict()


__all__ = ["BLUETOOTH_ASSESSMENT", "assess_bluetooth"]
