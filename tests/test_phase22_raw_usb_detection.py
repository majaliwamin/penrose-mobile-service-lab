from types import SimpleNamespace

from app.services.connectivity.raw_usb import scan_raw_usb


def test_raw_usb_recognizes_allowlisted_edl_without_reading_serial():
    class Descriptor:
        idVendor = 0x05C6
        idProduct = 0x9008
        bus = 2
        address = 7

        @property
        def iSerialNumber(self):
            raise AssertionError("serial strings must not be read")

    result = scan_raw_usb(finder=lambda **kwargs: [Descriptor()])
    assert result["status"] == "completed"
    assert len(result["devices"]) == 1
    device = result["devices"][0]
    assert device["brand"] == "Qualcomm"
    assert device["state"] == "EDL (QDLoader 9008)"
    assert device["vendor_id"] == "05C6"
    assert device["product_id"] == "9008"
    assert device["identity_confidence"] == "mode_only"


def test_raw_usb_filters_unrecognized_devices():
    result = scan_raw_usb(finder=lambda **kwargs: [
        SimpleNamespace(idVendor=0x046D, idProduct=0xC534, bus=1, address=2),
    ])
    assert result["status"] == "completed"
    assert result["devices"] == []


def test_raw_usb_recognizes_samsung_download_mode_without_claiming_model():
    result = scan_raw_usb(finder=lambda **kwargs: [
        SimpleNamespace(idVendor=0x04E8, idProduct=0x685D, bus=1, address=3),
    ])
    device = result["devices"][0]
    assert device["brand"] == "Samsung"
    assert device["state"] == "Download mode"
    assert device["identity_confidence"] == "mode_only"
    assert "exact model is not established" in device["hint"]


def test_raw_usb_reports_backend_error_without_claiming_no_device():
    def fail(**kwargs):
        raise OSError("backend unavailable")

    result = scan_raw_usb(finder=fail)
    assert result["status"] == "error"
    assert result["devices"] == []
    assert result["errors"] == ["OSError"]
    assert "failed" in result["detail"].lower()


def test_raw_usb_empty_scan_is_not_a_dead_board_diagnosis():
    result = scan_raw_usb(finder=lambda **kwargs: [])
    assert result["status"] == "completed"
    assert result["devices"] == []
    assert "no data transfers" in result["detail"]
