"""Regression tests for Phase 7 status classification, scan integrity and report sanitisation."""

from app.services.connectivity.guided_diagnostics import build_verification_report


def _usb(*, adb_status="ok", adb_summary="no_devices", adb_count=0,
         fastboot_status="ok", fastboot_count=0, physical_status="no_matching_devices",
         physical_count=0):
    return {
        "adb": {"status": adb_status, "summary": adb_summary, "count": adb_count},
        "fastboot": {"status": fastboot_status, "summary": "no_devices", "count": fastboot_count},
        "physical_usb": {"status": physical_status, "count": physical_count},
    }


def test_successful_empty_scans_are_reported_as_not_detected():
    report = build_verification_report(
        _usb(), {"status": "ok", "count": 0, "endpoints": []}, {"devices": []}
    )
    assert report["overall_status"] == "not_detected"
    assert report["scan_integrity"] == "complete"
    assert "failed scan" not in " ".join(report["guidance"]).lower()


def test_failed_scans_are_unknown_not_false_negative():
    report = build_verification_report(
        _usb(adb_status="error", adb_summary="error", fastboot_status="error",
             physical_status="error"),
        {"status": "error", "count": 0, "endpoints": []},
        {"devices": []},
    )
    assert report["overall_status"] == "unknown"
    assert report["scan_integrity"] == "partial_or_failed"
    assert any("does not mean the phone is absent" in item for item in report["guidance"])


def test_detected_windows_usb_without_adb_gets_driver_and_usb_mode_guidance():
    report = build_verification_report(
        _usb(physical_status="detected", physical_count=1),
        {"status": "ok", "count": 0, "endpoints": []},
        {"devices": []},
    )
    assert report["overall_status"] == "detected"
    assert any("OEM ADB interface driver" in item for item in report["guidance"])


def test_wifi_advertisement_is_not_misreported_as_connected():
    report = build_verification_report(
        _usb(),
        {
            "status": "ok",
            "count": 1,
            "endpoints": [{
                "connection_state": "discovered",
                "endpoint": "192.168.1.20:5555",
                "properties": {"service": "_adb-tls-connect"},
            }],
        },
        {"devices": []},
    )
    assert report["overall_status"] == "advertised"
    assert "192.168.1.20" not in str(report)
    assert any("not proof of pairing or connection" in item for item in report["guidance"])


def test_authorized_and_stale_states_are_distinguished():
    authorized = build_verification_report(
        _usb(adb_summary="ready", adb_count=1),
        {"status": "ok", "count": 0, "endpoints": []},
        {"devices": [{"connection_state": "authorized", "confidence": "high"}]},
    )
    stale = build_verification_report(
        _usb(adb_status="error", adb_summary="error", fastboot_status="error",
             physical_status="error"),
        {"status": "error", "count": 0, "endpoints": []},
        {"devices": [{"connection_state": "authorized", "confidence": "low",
                      "serial": "SECRET_SERIAL", "endpoint": "10.0.0.8:5555"}]},
    )
    assert authorized["overall_status"] == "authorized"
    assert stale["overall_status"] == "stale"
    assert "SECRET_SERIAL" not in str(stale)
    assert "10.0.0.8" not in str(stale)
    assert stale["safety"]["auto_pair_or_connect"] is False
