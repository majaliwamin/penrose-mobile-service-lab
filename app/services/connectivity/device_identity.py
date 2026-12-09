"""Evidence-based USB and Android device identity classification.

USB vendor IDs identify the USB vendor, not necessarily the phone's chipset.
All classifications include provenance and confidence; unknown values stay
unknown instead of being guessed.
"""

from __future__ import annotations

import re

_USB_ID = re.compile(r"(?:VID|VEN)_([0-9A-F]{4}).*?(?:PID|DEV)_([0-9A-F]{4})", re.IGNORECASE)

_USB_VENDORS = {
    "04E8": "Samsung",
    "18D1": "Google",
    "2717": "Xiaomi",
    "12D1": "Huawei",
    "22D9": "OPPO",
    "2D95": "vivo",
    "2A70": "OnePlus",
    "22B8": "Motorola",
    "0E8D": "MediaTek",
    "05C6": "Qualcomm",
    "0FCE": "Sony",
    "17EF": "Lenovo",
    "0B05": "ASUS",
    "1004": "LG",
    "0BB4": "HTC",
    "05AC": "Apple",
    "19D2": "ZTE",
    "2CB7": "Transsion",
}

_SAMSUNG_MODELS = {
    "SM-M135F": "Galaxy M13",
    "SM-M135FU": "Galaxy M13",
    "SM-M135F/DS": "Galaxy M13",
    "SM-M135F/DSN": "Galaxy M13",
    "SM-A145F": "Galaxy A14",
    "SM-A146P": "Galaxy A14 5G",
    "SM-A155F": "Galaxy A15",
    "SM-A156E": "Galaxy A15 5G",
    "SM-A235F": "Galaxy A23",
    "SM-A245F": "Galaxy A24",
    "SM-A256E": "Galaxy A25 5G",
    "SM-A346E": "Galaxy A34 5G",
    "SM-A546E": "Galaxy A54 5G",
    "SM-S901B": "Galaxy S22",
    "SM-S911B": "Galaxy S23",
    "SM-S921B": "Galaxy S24",
}


def _normal(value):
    return re.sub(r"\s+", " ", str(value or "").strip())


def parse_usb_ids(instance_id):
    """Extract public USB VID/PID values; never return the serial portion."""
    match = _USB_ID.search(str(instance_id or ""))
    if not match:
        return {"vendor_id": None, "product_id": None}
    return {
        "vendor_id": match.group(1).upper(),
        "product_id": match.group(2).upper(),
    }


def classify_usb_identity(instance_id="", friendly_name="", device_class=""):
    """Classify the USB vendor and interface mode from PnP evidence."""
    ids = parse_usb_ids(instance_id)
    vendor = _USB_VENDORS.get(ids["vendor_id"])
    name = _normal(friendly_name).casefold()
    cls = _normal(device_class).casefold()
    pid = ids["product_id"]

    mode = "usb_device"
    mode_confidence = "low"
    evidence = ["windows_pnp_instance_id"] if ids["vendor_id"] else ["windows_pnp_friendly_name"]
    combined = f"{name} {cls}"

    if "qdloader" in combined or "9008" == pid and ids["vendor_id"] == "05C6":
        mode, mode_confidence = "qualcomm_edl", "high"
    elif "preloader" in combined or (ids["vendor_id"] == "0E8D" and pid == "2000"):
        mode, mode_confidence = "mediatek_preloader", "high"
    elif "fastboot" in combined or "bootloader interface" in combined:
        mode, mode_confidence = "fastboot", "high"
    elif "adb interface" in combined or "android composite adb" in combined:
        mode, mode_confidence = "adb_interface", "high"
    elif "mtp" in combined or "portable device" in cls or "wpd" in cls:
        mode, mode_confidence = "mtp", "medium"
    elif vendor == "Apple":
        mode, mode_confidence = "apple_usb", "medium"

    return {
        **ids,
        "manufacturer": vendor,
        "usb_mode": mode,
        "vendor_confidence": "high" if vendor else "unknown",
        "mode_confidence": mode_confidence,
        "evidence": evidence,
        "limitations": [
            "USB VID/PID identifies the USB vendor/interface only; it does not prove the exact handset model or chipset."
        ],
    }


def _model_family(manufacturer, model, product, device):
    values = [_normal(value) for value in (model, product, device) if _normal(value)]
    joined = " ".join(values).upper().replace("_", "-")
    if not manufacturer:
        for brand in ("SAMSUNG", "TECNO", "INFINIX", "XIAOMI", "REDMI", "OPPO", "VIVO", "ONEPLUS", "HUAWEI", "MOTOROLA", "PIXEL"):
            if brand in joined:
                manufacturer = brand.title()
                break
    if manufacturer and manufacturer.casefold() == "samsung":
        for code, family in _SAMSUNG_MODELS.items():
            if code in joined:
                return manufacturer, family, "high"
        if re.search(r"\bSM-[A-Z0-9]+\b", joined):
            return manufacturer, "Samsung Galaxy (model family not mapped)", "medium"
    if manufacturer and manufacturer.casefold() in {"xiaomi", "redmi", "poco"}:
        if "REDMI" in joined:
            return manufacturer, "Redmi", "medium"
        if "POCO" in joined:
            return manufacturer, "POCO", "medium"
        return manufacturer, "Xiaomi (model family not mapped)", "low"
    if manufacturer and manufacturer.casefold() == "google" and "PIXEL" in joined:
        return manufacturer, "Google Pixel", "medium"
    if manufacturer and manufacturer.casefold() in {"tecno", "infinix", "oppo", "vivo", "oneplus", "huawei", "motorola"}:
        return manufacturer, f"{manufacturer} (model family not mapped)", "low"
    return manufacturer, None, "unknown"


def classify_android_properties(properties=None):
    """Return conservative manufacturer/model/chipset classification."""
    properties = properties or {}
    manufacturer = _normal(properties.get("manufacturer") or properties.get("brand"))
    model = _normal(properties.get("model"))
    product = _normal(properties.get("product"))
    device = _normal(properties.get("device") or properties.get("codename"))
    manufacturer, family, confidence = _model_family(manufacturer, model, product, device)

    platform = _normal(
        properties.get("soc") or properties.get("board_platform")
        or properties.get("hardware") or properties.get("platform")
    )
    platform_upper = platform.upper()
    chipset = None
    chipset_vendor = None
    if re.search(r"\bMT\d{4,5}\b|MEDIATEK", platform_upper):
        chipset, chipset_vendor = "MediaTek", "MediaTek"
    elif re.search(r"\b(SM\d{4,5}|MSM\d+|SDM\d+|QCOM)\b|SNAPDRAGON", platform_upper):
        chipset, chipset_vendor = "Qualcomm Snapdragon", "Qualcomm"
    elif "EXYNOS" in platform_upper:
        chipset, chipset_vendor = "Samsung Exynos", "Samsung"
    elif "KIRIN" in platform_upper or "HISILICON" in platform_upper:
        chipset, chipset_vendor = "HiSilicon Kirin", "HiSilicon"
    elif "TENSOR" in platform_upper:
        chipset, chipset_vendor = "Google Tensor", "Google"
    elif "UNISOC" in platform_upper or re.search(r"\bSC\d{4,5}\b", platform_upper):
        chipset, chipset_vendor = "UNISOC", "UNISOC"

    return {
        "manufacturer": manufacturer or None,
        "model": model or None,
        "model_family": family,
        "model_confidence": confidence,
        "chipset_family": chipset,
        "chipset_vendor": chipset_vendor,
        "chipset_confidence": "medium" if chipset else "unknown",
        "chipset_evidence": "Android read-only build properties" if chipset else None,
        "limitations": [
            "Chipset classification is a software-property hint, not a verified silicon or board-level identification."
        ],
    }


__all__ = [
    "classify_android_properties",
    "classify_usb_identity",
    "parse_usb_ids",
]
