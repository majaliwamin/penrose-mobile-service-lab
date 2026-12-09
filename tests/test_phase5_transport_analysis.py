"""Tests for rule-based Android USB/ADB transport analysis."""
from app.services.connectivity.transport_analysis import analyze_transport


def scans(adb="no_devices", fastboot="no_devices", physical="no_matching_devices",
          adb_tool="available", fastboot_tool="available", modes=()):
    return (
        {
            "adb": {"summary": adb, "count": 0},
            "fastboot": {"summary": fastboot, "count": 0},
            "physical_usb": {
                "status": physical,
                "devices": [
                    {"identification": {"usb_mode": mode}} for mode in modes
                ],
            },
        },
        [
            {"name": "adb", "status": adb_tool},
            {"name": "fastboot", "status": fastboot_tool},
        ],
    )


def test_detects_windows_usb_without_adb_and_recommends_driver_checks():
    usb, tools = scans(physical="detected")
    report = analyze_transport(usb, tools)
    finding = next(row for row in report["findings"] if row["code"] == "usb_seen_adb_missing")
    assert finding["severity"] == "high"
    assert any("Device Manager" in step for step in finding["recommended_checks"])
    assert report["read_only"] is True


def test_distinguishes_unauthorized_and_offline_states():
    for state, code in (("unauthorized", "adb_unauthorized"), ("offline", "adb_offline")):
        usb, tools = scans(adb=state, physical="detected")
        report = analyze_transport(usb, tools)
        assert code in {row["code"] for row in report["findings"]}


def test_detects_mtp_without_adb_interface():
    usb, tools = scans(modes=("mtp_interface",))
    report = analyze_transport(usb, tools)
    assert "mtp_without_adb" in {row["code"] for row in report["findings"]}


def test_detects_missing_adb_tool_before_transport_guidance():
    usb, tools = scans(adb_tool="unavailable")
    report = analyze_transport(usb, tools)
    assert report["findings"][0]["code"] == "adb_tool_unavailable"
    assert report["status"] == "attention_required"


def test_fastboot_only_is_not_misreported_as_normal_adb():
    usb, tools = scans(fastboot="ready")
    report = analyze_transport(usb, tools)
    assert "fastboot_only" in {row["code"] for row in report["findings"]}


def test_ready_adb_is_reported_operational():
    usb, tools = scans(adb="ready")
    report = analyze_transport(usb, tools)
    assert report["status"] == "operational"
    assert "adb_ready" in {row["code"] for row in report["findings"]}


def test_output_does_not_echo_serials_or_raw_scan_content():
    usb, tools = scans(adb="unauthorized")
    usb["adb"]["devices"] = [{"serial_masked": "SECRET-SERIAL"}]
    report = analyze_transport(usb, tools)
    assert "SECRET-SERIAL" not in repr(report)
    assert report["limits"]
