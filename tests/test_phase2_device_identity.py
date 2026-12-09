"""Regression coverage for evidence-based USB and Android identification."""

from app.services.connectivity.device_identity import (
    classify_android_properties,
    classify_usb_identity,
    parse_usb_ids,
)


def test_usb_vid_pid_are_extracted_without_serial():
    result = parse_usb_ids(r"USB\VID_04E8&PID_6860\PRIVATE_SERIAL_123")
    assert result == {"vendor_id": "04E8", "product_id": "6860"}
    assert "PRIVATE_SERIAL" not in str(result)


def test_samsung_usb_vendor_and_adb_interface_are_identified():
    result = classify_usb_identity(
        r"USB\VID_04E8&PID_6860\SERIAL123",
        "Samsung Android ADB Interface",
        "USB",
    )
    assert result["manufacturer"] == "Samsung"
    assert result["usb_mode"] == "adb_interface"
    assert result["vendor_confidence"] == "high"
    assert result["mode_confidence"] == "high"


def test_qualcomm_edl_and_mediatek_preloader_require_specific_evidence():
    edl = classify_usb_identity(
        r"USB\VID_05C6&PID_9008\DEVICE",
        "Qualcomm HS-USB QDLoader 9008",
        "USB",
    )
    preloader = classify_usb_identity(
        r"USB\VID_0E8D&PID_2000\DEVICE",
        "MediaTek USB Port",
        "USB",
    )
    assert edl["usb_mode"] == "qualcomm_edl"
    assert preloader["usb_mode"] == "mediatek_preloader"


def test_android_properties_identify_samsung_m13_without_guessing_chipset():
    result = classify_android_properties({
        "manufacturer": "samsung",
        "model": "SM_M135FU",
        "device": "m13",
        "product": "m13",
    })
    assert result["manufacturer"] == "samsung"
    assert result["model_family"] == "Galaxy M13"
    assert result["model_confidence"] == "high"
    assert result["chipset_family"] is None
    assert result["chipset_confidence"] == "unknown"


def test_chipset_family_uses_explicit_read_only_platform_property():
    result = classify_android_properties({
        "manufacturer": "TECNO",
        "model": "TECNO-CK8",
        "board_platform": "MT6769",
    })
    assert result["chipset_family"] == "MediaTek"
    assert result["chipset_confidence"] == "medium"
    assert "silicon" in result["limitations"][0]


def test_unknown_usb_vendor_and_model_remain_unknown():
    usb = classify_usb_identity(r"USB\VID_FFFF&PID_0001\DEVICE", "Unknown device", "USB")
    android = classify_android_properties({"model": "mystery-device"})
    assert usb["manufacturer"] is None
    assert usb["usb_mode"] == "usb_device"
    assert android["model_family"] is None
    assert android["chipset_family"] is None
