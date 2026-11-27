import json

import pytest

from app.engines.android_diagnostics import cli
from app.engines.android_diagnostics.commands import CommandResult
from app.engines.android_diagnostics.engine import (
    AndroidDiagnosticEngine,
    chipset_hint,
    is_valid_serial,
    normalise_log_limit,
    parse_battery,
    parse_properties,
)


class FakeRunner:
    def __init__(self, mapping):
        self.mapping = mapping
        self.calls = []

    def run(self, executable, args, timeout=None):
        self.calls.append((executable, tuple(args), timeout))
        return self.mapping.get((executable, tuple(args)), CommandResult(0, "", ""))


def test_property_parser():
    assert parse_properties("ro.product.model: [TECNO CK8]")["ro.product.model"] == "TECNO CK8"


def test_property_parser_real_getprop_format():
    output = (
        "[ro.product.manufacturer]: [TECNO]\n"
        "[ro.product.model]: [CK8]\n"
        "[ro.build.fingerprint]: [TECNO/CK8:12/ABC:user/release-keys]\n"
        "[ro.hardware]: []\n"
    )
    props = parse_properties(output)
    assert props["ro.product.manufacturer"] == "TECNO"
    assert props["ro.product.model"] == "CK8"
    assert props["ro.hardware"] == ""
    assert ":12/" in props["ro.build.fingerprint"]


def test_battery_parser():
    assert parse_battery("level: 12")["level"] == "12"


def test_battery_parser_tolerates_dumpsys_layout():
    output = (
        "Current Battery Service state:\n"
        "  AC powered: false\n"
        "  USB powered: true\n"
        "  status: 2\n"
        "  health: 2\n"
        "  level: 84\n"
    )
    values = parse_battery(output)
    assert values["USB powered"] == "true"
    assert values["status"] == "2"
    assert values["level"] == "84"


def test_chipset_hint():
    assert chipset_hint({"ro.hardware": "mt6789"}).startswith("MediaTek")


@pytest.mark.parametrize(
    "props, vendor",
    [
        ({"ro.hardware": "qc8998"}, "Qualcomm"),
        ({"ro.board.platform": "exynos9820"}, "Samsung Exynos"),
        ({"ro.soc.model": "Google Tensor G3"}, "Google Tensor"),
        ({"ro.hardware": "custom_mt6789_board"}, "MediaTek"),
    ],
)
def test_chipset_hint_vendors(props, vendor):
    assert chipset_hint(props).startswith(vendor)


def test_chipset_hint_avoids_broad_substring_matches():
    assert chipset_hint({"ro.hardware": "som.custom"}) is None
    assert chipset_hint({"ro.board.platform": "unknown"}) is None


def test_device_diagnostic():
    serial = "TEST123"
    props = "ro.product.manufacturer: [TECNO]\nro.product.model: [CK8]\nro.hardware: [mt6789]\n"
    mapping = {
        ("adb", ("-s", serial, "shell", "getprop")): CommandResult(0, props, ""),
        ("adb", ("-s", serial, "shell", "dumpsys", "battery")):
            CommandResult(0, "level: 12\nstatus: 2\nUSB powered: true\n", "")
    }
    report = AndroidDiagnosticEngine(FakeRunner(mapping)).diagnose(serial)
    assert report.device.manufacturer == "TECNO"
    assert report.device.model == "CK8"
    assert report.device.battery_level == "12"
    assert report.device.battery_status_label == "charging"
    assert report.device.charging_source == "USB"
    assert any(f.code == "BATTERY_LOW" for f in report.findings)


def test_real_getprop_output_is_used_in_report():
    serial = "TEST123"
    props = (
        "[ro.product.manufacturer]: [TECNO]\n"
        "[ro.product.model]: [CK8]\n"
        "[ro.build.version.release]: [12]\n"
        "[ro.hardware]: [mt6789]\n"
    )
    mapping = {
        ("adb", ("-s", serial, "shell", "getprop")): CommandResult(0, props, ""),
        ("adb", ("-s", serial, "shell", "dumpsys", "battery")):
            CommandResult(0, "level: 60\n", ""),
    }
    report = AndroidDiagnosticEngine(FakeRunner(mapping)).diagnose(serial)
    assert report.device.manufacturer == "TECNO"
    assert report.device.model == "CK8"
    assert report.device.android_release == "12"
    assert report.device.chipset_hint.startswith("MediaTek")
    assert report.raw_properties["ro.product.model"] == "CK8"


@pytest.mark.parametrize("serial", ["invalid serial", "", "bad;serial", "$(id)", "bad|pipe", None])
def test_invalid_serial(serial):
    with pytest.raises(ValueError):
        AndroidDiagnosticEngine(FakeRunner({})).diagnose(serial)


def test_valid_serial_helper():
    assert is_valid_serial("emulator-5554")
    assert is_valid_serial("0123456789ABCDEF")
    assert not is_valid_serial("device;name")


def test_list_adb_devices_ignores_daemon_and_header():
    output = (
        "List of devices attached\n"
        "daemon started successfully *\n"
        "\n"
        "TEST123\tdevice product:TECNO model:CK8\n"
        "BAD456\tunauthorized\n"
        "OFF789\toffline\n"
        "PERM000\tno permissions (user in plugdev group)\n"
    )
    runner = FakeRunner({("adb", ("devices", "-l")): CommandResult(0, output, "")})
    devices, errors = AndroidDiagnosticEngine(runner).list_adb_devices()
    assert devices == [
        ("TEST123", "device"),
        ("BAD456", "unauthorized"),
        ("OFF789", "offline"),
        ("PERM000", "no permissions"),
    ]
    assert errors == []


def test_list_adb_devices_error():
    runner = FakeRunner({("adb", ("devices", "-l")): CommandResult(1, "", "adb failed")})
    devices, errors = AndroidDiagnosticEngine(runner).list_adb_devices()
    assert devices == []
    assert errors == ["adb failed"]


def test_log_collection_is_bounded():
    serial = "TEST123"
    logs = "\n".join(f"line {i}" for i in range(500))
    mapping = {
        ("adb", ("-s", serial, "shell", "getprop")): CommandResult(0, "", ""),
        ("adb", ("-s", serial, "shell", "dumpsys", "battery")): CommandResult(0, "", ""),
        ("adb", ("-s", serial, "logcat", "-d", "-t", "300")): CommandResult(0, logs, ""),
    }
    runner = FakeRunner(mapping)
    report = AndroidDiagnosticEngine(runner).diagnose(serial, include_logs=True, log_lines=1000)
    assert len(report.log_excerpt) == 300
    assert ("adb", ("-s", serial, "logcat", "-d", "-t", "300"), 20) in runner.calls


def test_log_limit_normalisation():
    assert normalise_log_limit(1000) == 300
    assert normalise_log_limit(-2) == 1
    assert normalise_log_limit("not-a-number") == 150


def test_diagnose_all_skips_fastboot_duplicate_and_reports_errors():
    devices_out = "List of devices attached\nTEST123\tdevice\n"
    fastboot_out = "TEST123\tfastboot\nFB999\tfastboot\n"
    mapping = {
        ("adb", ("devices", "-l")): CommandResult(0, devices_out, ""),
        ("fastboot", ("devices",)): CommandResult(0, fastboot_out, ""),
        ("adb", ("-s", "TEST123", "shell", "getprop")): CommandResult(0, "", ""),
        ("adb", ("-s", "TEST123", "shell", "dumpsys", "battery")): CommandResult(0, "", ""),
    }
    reports = AndroidDiagnosticEngine(FakeRunner(mapping)).diagnose_all()
    assert [r.device.serial for r in reports] == ["TEST123", "FB999"]
    assert reports[1].findings[0].code == "FASTBOOT_DETECTED"


def test_cli_outputs_json(monkeypatch, capsys):
    serial = "TEST123"
    mapping = {
        ("adb", ("-s", serial, "shell", "getprop")):
            CommandResult(0, "[ro.product.model]: [CK8]\n", ""),
        ("adb", ("-s", serial, "shell", "dumpsys", "battery")):
            CommandResult(0, "level: 12\n", ""),
    }
    monkeypatch.setattr(cli, "AndroidDiagnosticEngine", lambda: AndroidDiagnosticEngine(FakeRunner(mapping)))
    code = cli.main(["--serial", serial])
    captured = capsys.readouterr()
    assert code == 0
    payload = json.loads(captured.out)
    assert payload[0]["device"]["model"] == "CK8"
