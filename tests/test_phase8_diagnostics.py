import json
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app.api.server import build_server
from app.engines.android_diagnostics.commands import CommandResult
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.adapters import (
    DeviceGateway,
    ReadOnlyCommandError,
    SafeCommandRunner,
    validate_read_only,
)
from app.services.diagnostics.battery_diagnostics import collect_battery
from app.services.diagnostics.config import DiagnosticThresholds
from app.services.diagnostics.device_identification import collect_device
from app.services.diagnostics.fault_correlation import evaluate_rules
from app.services.diagnostics.instruments import InstrumentManager
from app.services.diagnostics.log_intelligence import (
    analyse_logs,
    classify,
    normalise_timestamp,
)

SERIAL = "TEST123"

PROPERTIES = """[ro.product.manufacturer]: [Tecno]
[ro.product.model]: [CK8]
[ro.product.device]: [ck8]
[ro.build.version.release]: [13]
[ro.build.fingerprint]: [TECNO/CK8/GL:13/ABC:user/release-keys]
[ro.product.cpu.abi]: [arm64-v8a]
[ro.board.platform]: [mt6789]
[ro.boot.dynamic_partitions]: [true]"""

BATTERY = """level: 12
status: 3
health: 2
voltage: 3200
temperature: 620
technology: Li-ion
current now: -150000"""

CPUINFO = "\n".join(["processor : 0", "processor : 1", "model name : ARMv8", "cpu MHz : 2400"] * 1)
STAT = "cpu  100 0 20 10 5 0 0 0"
MEMINFO = "MemTotal:       4000000 kB\nMemAvailable:    200000 kB\n"
DF = "Filesystem Size Used Avail Use%\n/dev/block/data 128G 100G 28G 79%\n"
MOUNTS = "/dev/block/data /data ext4 rw,nosuid,nodev 0 0\n"
THERMAL = "Temperature: 900\nThermalService: throttling indicator\n"
DISKSTATS = "I/O error on mmc\nfailure reported\n"
WIFI = "Wi-Fi is enabled\n"
TELEPHONY = "mSimState: READY\nsignalStrength: 22 asu\n"
USB = "Connected to USB\n"
FEATURES = "feature:android.hardware.camera\nfeature:android.hardware.camera.front\nfeature:android.hardware.location.gps\n"
SENSORS = "Sensor list: accelerometer, gyroscope, magnetometer, proximity, light sensor, barometer, fingerprint\n"

LOG_LINES = [
    "11-27 10:00:00.001 E ThermalService: temperature high alice@example.com",
    "11-27 10:00:00.002 E ThermalService: temperature high alice@example.com",
    "11-27 10:00:00.003 E ThermalService: temperature high alice@example.com",
    "11-27 10:00:00.004 E ThermalService: temperature high alice@example.com",
    "11-27 10:00:00.005 E ThermalService: temperature high alice@example.com",
    "11-27 10:00:01.001 E ChargingService: usb disconnect error token=abcdefghijklmnop",
    "11-27 10:00:01.002 E ChargingService: usb disconnect error token=abcdefghijklmnop",
    "11-27 10:00:01.003 E ChargingService: usb disconnect error token=abcdefghijklmnop",
    "11-27 10:00:02.001 E StorageService: i/o error on /data",
    "11-27 10:00:02.002 E StorageService: i/o error on /data",
    "11-27 10:00:02.003 E StorageService: i/o error on /data",
    "11-27 10:00:03.001 E AndroidRuntime: fatal exception in app",
    "11-27 10:00:03.002 E AndroidRuntime: fatal exception in app",
    "11-27 10:00:03.003 E AndroidRuntime: fatal exception in app",
    "11-27 10:00:04.001 E CameraService: camera failed",
    "11-27 10:00:04.002 E CameraService: camera failed",
    "11-27 10:00:04.003 E CameraService: camera failed",
    "11-27 10:00:05.001 E TelephonyService: call +15551234567 from bob@example.com",
]


class FakeRunner:
    """Explicit test double. It never executes a real process."""

    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def locate(self, executable):
        return True

    def run(self, executable, args, timeout=None):
        key = (str(executable), tuple(str(arg) for arg in args))
        self.calls.append(key)
        if key in self.responses:
            return self.responses[key]
        return CommandResult(0, "", "")


def adb_key(*shell_command):
    return ("adb", ("-s", SERIAL, "shell", *shell_command))


def make_gateway():
    responses = {
        ("adb", ("devices", "-l")): CommandResult(0, f"List of devices attached\n{SERIAL} device product:ck8\n", ""),
        ("fastboot", ("devices",)): CommandResult(0, "", ""),
        adb_key("getprop"): CommandResult(0, PROPERTIES, ""),
        adb_key("dumpsys", "battery"): CommandResult(0, BATTERY, ""),
        adb_key("dumpsys", "batteryproperties"): CommandResult(0, "cycle_count: 512\n", ""),
        adb_key("cat", "/proc/cpuinfo"): CommandResult(0, CPUINFO, ""),
        adb_key("cat", "/proc/stat"): CommandResult(0, STAT, ""),
        adb_key("cat", "/proc/meminfo"): CommandResult(0, MEMINFO, ""),
        adb_key("dumpsys", "cpuinfo"): CommandResult(0, "12% 1% com.example/app\n8% 2% system\n", ""),
        adb_key("df", "-h", "/data"): CommandResult(0, DF, ""),
        adb_key("cat", "/proc/mounts"): CommandResult(0, MOUNTS, ""),
        adb_key("dumpsys", "diskstats"): CommandResult(0, DISKSTATS, ""),
        adb_key("dumpsys", "thermalservice"): CommandResult(0, THERMAL, ""),
        adb_key("cat", "/sys/class/thermal/thermal_zone0/temp"): CommandResult(0, "880\n", ""),
        adb_key("dumpsys", "wifi"): CommandResult(0, WIFI, ""),
        adb_key("dumpsys", "telephony.registry"): CommandResult(0, TELEPHONY, ""),
        adb_key("dumpsys", "usb"): CommandResult(0, USB, ""),
        adb_key("pm", "list", "features"): CommandResult(0, FEATURES, ""),
        adb_key("wm", "size"): CommandResult(0, "Physical size: 1080x2400\n", ""),
        adb_key("settings", "get", "system", "user_rotation"): CommandResult(0, "0\n", ""),
        adb_key("settings", "get", "global", "airplane_mode_on"): CommandResult(0, "0\n", ""),
        adb_key("settings", "get", "global", "bluetooth_on"): CommandResult(0, "1\n", ""),
        adb_key("dumpsys", "sensorservice"): CommandResult(0, SENSORS, ""),
        ("adb", ("-s", SERIAL, "shell", "logcat", "-d", "-t", "150")): CommandResult(0, "\n".join(LOG_LINES), ""),
    }
    fake = FakeRunner(responses)
    safe = SafeCommandRunner(fake)
    return DeviceGateway(safe), safe, fake


def make_service(db_path):
    gateway, safe, fake = make_gateway()
    service = DiagnosticsWorkspaceService(db_path, gateway=gateway, instruments=InstrumentManager())
    return service, safe, fake


def test_read_only_allowlist_rejects_destructive_commands():
    assert validate_read_only("adb", ["devices", "-l"]) == ("devices", "-l")
    assert validate_read_only("adb", ["-s", SERIAL, "shell", "getprop"])
    for args in (
        ["-s", SERIAL, "shell", "reboot"],
        ["-s", SERIAL, "shell", "settings", "put", "global", "x", "1"],
        ["-s", SERIAL, "shell", "dd", "if=/dev/zero"],
        ["-s", SERIAL, "shell", "cat", "/data/data/private"],
    ):
        with pytest.raises(ReadOnlyCommandError):
            validate_read_only("adb", args)
    with pytest.raises(ReadOnlyCommandError):
        validate_read_only("fastboot", ["-s", SERIAL, "flash", "boot", "x.img"])


def test_device_identification_provenance_and_fastboot_partial():
    gateway, safe, _ = make_gateway()
    profile = collect_device(gateway, SERIAL, "device")
    assert profile.fields["manufacturer"].status == "detected"
    assert profile.fields["manufacturer"].source == "adb_shell_getprop"
    assert profile.fields["chipset_family"].status == "inferred"
    assert profile.fields["chipset_family"].reason
    assert profile.fields["usb_connection"].status == "detected"
    assert profile.fields["adb_available"].value is True
    assert all(call[0] != "fastboot" for call in safe.invocations)

    fastboot = DeviceGateway(SafeCommandRunner(FakeRunner({
        ("fastboot", ("devices",)): CommandResult(0, "BOOT123\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:product")): CommandResult(0, "product: tecno\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:model")): CommandResult(0, "model: CK8\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:board")): CommandResult(0, "board: ck8\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:hwrev")): CommandResult(0, "hwrev: unknown\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:version-baseband")): CommandResult(0, "version-baseband: MOLY\n", ""),
        ("fastboot", ("-s", "BOOT123", "getvar:version-bootloader")): CommandResult(0, "version-bootloader: 1.0\n", ""),
    })))
    partial = collect_device(fastboot, "BOOT123", "fastboot")
    assert partial.fields["model"].status == "detected"
    assert partial.fields["hardware_revision"].status == "unavailable"
    assert partial.fields["battery_level"].status == "unavailable"
    assert partial.fields["battery_level"].reason


def test_battery_thresholds_without_capacity_claims():
    gateway, _, _ = make_gateway()
    tests = collect_battery(gateway, SERIAL, DiagnosticThresholds())
    result = tests[0]
    names = [item.name for item in result.observed_evidence]
    assert "battery_temperature_c" in names
    assert result.status == "warning"
    assert not any("capacity" in name or "health_percent" in name for name in names)
    temperature = next(item for item in result.observed_evidence if item.name == "battery_temperature_c")
    assert temperature.value == 62.0
    assert any("threshold" in note.lower() for note in result.limitations)


def test_storage_cpu_thermal_and_sensor_results():
    gateway, safe, _ = make_gateway()
    thresholds = DiagnosticThresholds()
    from app.services.diagnostics.cpu_performance_diagnostics import (
        collect_cpu_performance,
    )
    from app.services.diagnostics.sensor_diagnostics import collect_sensors
    from app.services.diagnostics.storage_diagnostics import collect_storage
    from app.services.diagnostics.thermal_diagnostics import collect_thermal

    storage = collect_storage(gateway, SERIAL, thresholds)
    cpu = collect_cpu_performance(gateway, SERIAL, thresholds)
    thermal = collect_thermal(gateway, SERIAL, thresholds)
    sensors = collect_sensors(gateway, SERIAL, {"sensor.proximity": "pass"})
    assert any(test.key == "storage.mount_state" and test.status == "passed" for test in storage)
    assert cpu[0].status == "warning"
    assert thermal[0].status == "warning"
    assert any(item.status == "manual" for item in sensors[0].observed_evidence)
    assert all("reboot" not in args and "flash" not in args for _, args in safe.invocations)


def test_log_intelligence_classifies_redacts_and_groups():
    summary = analyse_logs(LOG_LINES, DiagnosticThresholds())
    assert summary.categories["storage"] >= 3
    assert summary.categories["app_crash"] >= 3
    assert summary.severities["error"] + summary.severities["critical"] >= 10
    assert any(item["exceeds_threshold"] for item in summary.repeated_events)
    stored = json.dumps(summary.to_dict())
    assert "alice@example.com" not in stored
    assert "abcdefghijklmnop" not in stored
    assert "+15551234567" not in stored
    assert "[EMAIL_REDACTED]" in stored
    assert "[SECRET_REDACTED]" in stored
    assert classify("E CameraService: camera failed")[0] == "camera"
    assert normalise_timestamp("11-27 10:00:00.001 E test").startswith("logcat:")


def test_rule_contract_and_configurable_thresholds():
    service, _, _ = make_service(None)
    session = service.run_session(serial=SERIAL)
    ids = {item["finding_id"] for item in session["findings"]}
    assert {
        "BATTERY_TEMP_INDICATOR", "CHARGING_DISCONNECT_INDICATOR", "STORAGE_CRASH_CORRELATION",
        "THERMAL_CPU_THROTTLE", "CAMERA_SERVICE_FAILURES",
    }.issubset(ids)
    for finding in session["findings"]:
        for key in (
            "finding_id", "title", "category", "severity", "observed_evidence", "possible_causes",
            "confidence_level", "confidence_rationale", "recommended_inspection_steps",
            "required_tools", "physical_inspection_required", "limitations",
        ):
            assert key in finding
        assert len(finding["possible_causes"]) > 1
        assert finding["confidence_level"] in {"high", "medium", "low"}
        assert finding["physical_inspection_required"] in {"yes", "no", "unknown"}
    lowered = json.dumps(session["findings"]).lower()
    assert "confirmed hardware failure" not in lowered or "not a confirmed hardware failure" in lowered

    strict = DiagnosticThresholds(battery_temperature_warning_c=90.0)
    assert all(item.finding_id != "BATTERY_TEMP_INDICATOR" for item in evaluate_rules(
        _session_result(session), strict
    ))


def _session_result(data):
    from app.services.diagnostics.service import _result_from_dict

    return _result_from_dict(data)


def test_service_persistence_observations_repair_and_reports(isolated_data_dir):
    service, safe, fake = make_service(isolated_data_dir / "phase8.sqlite3")
    session = service.run_session(serial=SERIAL, observations={"camera.rear": "pass"})
    assert session["id"] == 1
    assert session["status"] == "completed"
    assert any(item["status"] == "manual" for item in session["tests"])
    assert service.get_session(1)["device"]["serial"].startswith("***")
    assert len(service.list_sessions()) == 1

    service.add_observation(1, "Charging port is loose; contact alice@example.com", kind="observation")
    detailed = service.get_session(1)
    assert "alice@example.com" not in json.dumps(detailed)
    assert "[EMAIL_REDACTED]" in json.dumps(detailed)
    assert any(item["kind"] == "observation" for item in detailed["observations"])

    repair = service.create_repair_record("R-8-1", device_identifier=SERIAL)
    session = service.link_session(1, repair["id"])
    assert session["repair_record"]["reference"] == "R-8-1"

    html_artifact = service.export_report(1, "html")
    pdf_artifact = service.export_report(1, "pdf")
    html_path = Path(html_artifact["path"])
    pdf_path = Path(pdf_artifact["path"])
    assert "Device identification with provenance" in html_path.read_text(encoding="utf-8")
    pdf_bytes = pdf_path.read_bytes()
    assert pdf_bytes.startswith(b"%PDF-1.4")
    assert pdf_bytes.endswith(b"%%EOF")
    try:
        from pypdf import PdfReader
    except ImportError:
        pass
    else:
        reader = PdfReader(str(pdf_path))
        assert reader.pages
        assert "Diagnostic report" in reader.pages[0].extract_text()
    assert len(service.list_reports(1)) == 2
    assert all(args[0:2] == ("-s", SERIAL) or args[0] in {"devices"} or args[1] == "devices"
               for _, args in fake.calls)
    assert not any(token in args for _, args in safe.invocations for token in ("reboot", "flash", "erase"))


def test_settings_instruments_and_no_device_state(isolated_data_dir):
    service, _, _ = make_service(isolated_data_dir / "phase8-settings.sqlite3")
    settings = service.update_settings({"battery_temperature_warning_c": 50})
    assert settings["thresholds"]["battery_temperature_warning_c"] == 50.0
    instrument_states = service.instruments()
    assert instrument_states
    assert all(item["status"] in {"unavailable", "detected", "error"} for item in instrument_states)
    assert all(item["connected"] is False for item in instrument_states)
    assert all(item["status"] != "unavailable" or item["reason"] for item in instrument_states)
    capabilities = service.instrument_capabilities()
    assert len(capabilities) == len(instrument_states)
    assert all(item["physical_validation"] == "not_run" for item in capabilities)
    assert all(item["protocol_status"] == "unsupported" for item in capabilities)
    service.gateway = DeviceGateway(SafeCommandRunner(FakeRunner({
        ("adb", ("devices", "-l")): CommandResult(0, "List of devices attached\n", ""),
        ("fastboot", ("devices",)): CommandResult(0, "", ""),
    })))
    empty = service.run_session(serial=None, modules=["battery"])
    assert empty["status"] == "completed"
    assert empty["tests"][0]["status"] == "unsupported"
    assert "No Android device" in json.dumps(empty["tests"])


def test_api_phase8_workflow(isolated_data_dir):
    service, _, _ = make_service(isolated_data_dir / "phase8-api.sqlite3")
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase7-api.sqlite3", diagnostics=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(path, payload=None):
        data = json.dumps(payload).encode("utf-8") if payload is not None else None
        req = urllib.request.Request(
            base + path, data=data, method="POST" if data else "GET",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))

    try:
        status, devices = call("/api/diagnostics/devices")
        assert status == 200 and devices["devices"][0]["serial"] == SERIAL
        status, session = call("/api/diagnostics/session", {
            "serial": SERIAL, "modules": ["battery", "log_intelligence"], "include_logs": True
        })
        assert status == 201 and session["findings"]
        status, index = call("/")
        assert status == 200 and "POST /api/diagnostics/session" in index["endpoints"]
        status, sessions = call("/api/diagnostics/sessions")
        assert status == 200 and len(sessions) == 1
        status, detail = call("/api/diagnostics/session/1")
        assert status == 200 and detail["device"]["fields"]
        status, observation = call("/api/diagnostics/session/1/observation", {
            "text": "Review USB cable with meter", "kind": "recommendation"
        })
        assert status == 201 and observation["kind"] == "recommendation"
        status, repair = call("/api/diagnostics/repair-record", {"reference": "API-1"})
        assert status == 201
        status, linked = call("/api/diagnostics/session/1/link", {"repair_record_id": repair["id"]})
        assert status == 200 and linked["repair_record"]["reference"] == "API-1"
        status, artifact = call("/api/diagnostics/report", {"session_id": 1, "format": "html"})
        assert status == 201 and artifact["format"] == "html"
        status, cancel = call("/api/diagnostics/cancel", {"token": "abc"})
        assert status == 200 and cancel["cancellation_requested"] is True
        with pytest.raises(urllib.error.HTTPError) as exc:
            call("/api/diagnostics/report", {"session_id": 999, "format": "html"})
        assert exc.value.code == 400
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
