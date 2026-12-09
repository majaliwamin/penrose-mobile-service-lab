"""Integration tests for Windows PnP problem-code evidence."""
import json

from app.services.connectivity.connection_analysis import analyze_usb_connection
from app.services.connectivity.windows_usb import parse_pnp_devices


def _row(problem_code):
    return {
        "Class": "USB",
        "FriendlyName": "Samsung Android USB Device",
        "InstanceId": "USB\\VID_04E8&PID_6860\\SERIAL-DO-NOT-LEAK",
        "Status": "OK",
        "ProblemCode": problem_code,
    }


def test_pnp_problem_code_is_parsed_and_serial_masked():
    rows = parse_pnp_devices(json.dumps(_row(28)))
    assert len(rows) == 1
    assert rows[0]["problem"]["category"] == "driver_not_installed"
    assert "SERIAL-DO-NOT-LEAK" not in rows[0]["instance_id_masked"]


def test_connection_analysis_uses_problem_code_even_if_status_is_ok():
    rows = parse_pnp_devices(json.dumps(_row(43)))
    result = analyze_usb_connection({
        "adb": {"summary": "no_devices"},
        "fastboot": {"summary": "no_devices"},
        "physical_usb": {"status": "detected", "devices": rows},
    })
    assert result["code"] == "windows_pnp_device_error"
    assert result["evidence"]["pnp_problem_codes"] == [43]
    assert "reported a problem" in result["cause"].lower()


def test_zero_problem_code_does_not_create_false_alarm():
    rows = parse_pnp_devices(json.dumps(_row(0)))
    result = analyze_usb_connection({
        "adb": {"summary": "no_devices"},
        "fastboot": {"summary": "no_devices"},
        "physical_usb": {"status": "detected", "devices": rows},
    })
    assert result["code"] == "usb_present_adb_missing"
    assert result["evidence"]["pnp_problem_count"] == 0
