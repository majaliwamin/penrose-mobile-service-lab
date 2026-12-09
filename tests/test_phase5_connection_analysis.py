"""Tests for deterministic USB/ADB failure classification."""

from app.services.connectivity.connection_analysis import analyze_usb_connection


def report(adb="no_devices", fastboot="no_devices", pnp="no_matching_devices", devices=None):
    return {
        "adb": {"summary": adb},
        "fastboot": {"summary": fastboot},
        "physical_usb": {"status": pnp, "devices": devices or []},
    }


def test_authorized_adb_is_reported_as_ready():
    result = analyze_usb_connection(report(adb="ready", pnp="detected"))
    assert result["code"] == "adb_ready"
    assert result["severity"] == "success"
    assert result["read_only"] is True


def test_unauthorized_device_gets_authorization_guidance():
    result = analyze_usb_connection(report(adb="unauthorized"))
    assert result["code"] == "adb_authorization_required"
    assert any("authorization prompt" in item.lower() for item in result["actions"])


def test_offline_is_not_misclassified_as_missing_usb():
    result = analyze_usb_connection(report(adb="offline", pnp="detected"))
    assert result["code"] == "adb_transport_offline"


def test_mtp_without_adb_is_distinguished():
    result = analyze_usb_connection(report(
        adb="no_devices",
        pnp="detected",
        devices=[{"name": "MTP USB Device", "status": "ok"}],
    ))
    assert result["code"] == "mtp_without_adb_interface"


def test_windows_pnp_problem_takes_priority():
    result = analyze_usb_connection(report(
        adb="no_devices",
        pnp="detected",
        devices=[{"name": "Samsung Android ADB Interface", "status": "error"}],
    ))
    assert result["code"] == "windows_pnp_device_error"
    assert result["evidence"]["pnp_problem_count"] == 1


def test_fastboot_only_is_not_called_an_adb_failure():
    result = analyze_usb_connection(report(adb="no_devices", fastboot="ready"))
    assert result["code"] == "fastboot_mode_only"


def test_no_device_and_tool_error_are_separate():
    assert analyze_usb_connection(report())["code"] == "no_usb_phone_detected"
    assert analyze_usb_connection(report(adb="error"))["code"] == "adb_tool_or_server_error"


def test_unknown_evidence_does_not_invent_a_cause():
    result = analyze_usb_connection({})
    assert result["code"] == "insufficient_connection_evidence"
    assert result["read_only"] is True
