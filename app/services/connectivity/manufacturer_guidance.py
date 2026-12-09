"""Conservative OEM-aware USB/ADB troubleshooting guidance.

Manufacturer labels are evidence, not permission to fetch or install drivers.
This module emits manual checks only and never performs device operations.
"""
from __future__ import annotations

OEM_GUIDANCE = {
    "samsung": {
        "label": "Samsung",
        "checks": [
            "Check Windows Device Manager for the Samsung or Android ADB interface; MTP visibility alone does not establish ADB readiness.",
            "Use Samsung's official support channel to identify the correct USB driver for this Windows version before changing drivers.",
            "On the phone, unlock it, select File Transfer when prompted, and approve this computer's USB debugging key.",
        ],
    },
    "google": {
        "label": "Google Pixel",
        "checks": [
            "Check whether Windows lists an Android ADB interface rather than only a portable/MTP device.",
            "Use Google's official Android USB driver documentation for supported Windows driver guidance; do not substitute an unverified third-party package.",
            "Unlock the phone and approve the USB debugging authorization prompt.",
        ],
    },
    "xiaomi": {
        "label": "Xiaomi / Redmi / POCO",
        "checks": [
            "Confirm the phone is unlocked and its USB preference is set to File Transfer when available.",
            "Check Device Manager for an Android ADB interface and any reported device status code.",
            "Use Xiaomi's official regional support guidance for model-specific Windows driver requirements; do not infer a driver package from VID/PID alone.",
        ],
    },
    "motorola": {
        "label": "Motorola",
        "checks": [
            "Check Device Manager for the Motorola/Android ADB interface and its status.",
            "Consult Motorola's official support resources for the exact model and Windows version before installing a driver.",
            "Unlock the phone and accept the USB debugging prompt.",
        ],
    },
    "huawei": {
        "label": "Huawei / Honor",
        "checks": [
            "Check the phone's USB connection mode and whether Windows exposes an ADB interface in addition to MTP.",
            "Use the manufacturer's official support channel for the exact model and region; do not assume a bundled desktop utility is required.",
            "Unlock the phone and approve the computer's debugging authorization if prompted.",
        ],
    },
    "oppo": {
        "label": "OPPO",
        "checks": [
            "Check Device Manager for an Android ADB interface rather than relying on MTP detection alone.",
            "Confirm USB debugging is enabled and the phone is unlocked before reconnecting.",
            "Use OPPO's official support guidance for the exact model if Windows reports a driver error.",
        ],
    },
    "vivo": {
        "label": "vivo",
        "checks": [
            "Check Device Manager for the Android ADB interface and its status code.",
            "Confirm the phone is unlocked, USB debugging is enabled, and the computer authorization prompt is accepted.",
            "Use vivo's official support guidance for the exact model before changing drivers.",
        ],
    },
    "oneplus": {
        "label": "OnePlus",
        "checks": [
            "Check Device Manager for an Android ADB interface; MTP alone does not confirm ADB.",
            "Unlock the phone and accept the USB debugging authorization prompt.",
            "Consult OnePlus official support resources for model-specific driver guidance if Windows reports an interface error.",
        ],
    },
    "sony": {
        "label": "Sony",
        "checks": [
            "Check Device Manager for the Android ADB interface and its status code.",
            "Use Sony's official support resources for the exact model and Windows version before changing drivers.",
            "Unlock the phone and approve USB debugging authorization.",
        ],
    },
    "tecno": {
        "label": "TECNO",
        "checks": [
            "Check Device Manager for an Android ADB interface; portable-device/MTP visibility is not sufficient.",
            "Confirm File Transfer mode, USB debugging, and the on-device authorization prompt.",
            "Use TECNO/Carlcare official support for the exact model if a Windows driver error is reported.",
        ],
    },
    "infinix": {
        "label": "Infinix",
        "checks": [
            "Check Device Manager for an Android ADB interface and record any status code.",
            "Confirm File Transfer mode, USB debugging, and the on-device authorization prompt.",
            "Use Infinix/Carlcare official support for the exact model before changing drivers.",
        ],
    },
}

_ALIASES = {
    "redmi": "xiaomi", "poco": "xiaomi", "pixel": "google",
    "honor": "huawei", "tecno mobile": "tecno",
}


def _key(value):
    text = str(value or "").strip().casefold()
    for brand in sorted((*OEM_GUIDANCE, *_ALIASES), key=len, reverse=True):
        if text == brand or text.startswith(brand + " ") or text.startswith(brand + "-"):
            return _ALIASES.get(brand, brand)
    return None


def manufacturer_guidance(*, manufacturer=None, model=None, evidence=None):
    """Return OEM-specific manual checks only when manufacturer evidence exists."""
    key = _key(manufacturer) or _key(model)
    if not key:
        return {
            "manufacturer": None,
            "identified": False,
            "source": "no reliable manufacturer evidence",
            "checks": [
                "Use the generic USB/ADB diagnosis and inspect Device Manager before changing drivers.",
                "Do not select an OEM driver based only on an ambiguous USB vendor or product identifier.",
            ],
            "read_only": True,
        }
    profile = OEM_GUIDANCE[key]
    return {
        "manufacturer": profile["label"],
        "identified": True,
        "source": str(evidence or "reported Android build property")[:80],
        "checks": list(profile["checks"]),
        "read_only": True,
    }


__all__ = ["manufacturer_guidance"]
