import hashlib
import json
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.server import build_server
from app.core.audit import AuditService
from app.core.database import init_db, session_scope
from app.engines.android_diagnostics.commands import CommandResult
from app.models.diagnostics import DiagnosticSession, RepairRecord
from app.models.firmware import (
    ArchiveStatus,
    FirmwareFormat,
    SignatureStatus,
    SourceClassification,
)
from app.services.diagnostics.redaction import mask_identifier
from app.services.firmware import FirmwareWorkspaceService
from app.services.firmware.schemas import (
    FirmwareMetadata,
    FormatIdentification,
    IntegrityResult,
)
from app.services.repair import (
    ModifyingActionsDisabled,
    RepairCommandGateway,
    RepairOperationError,
    RepairWorkspaceService,
    confirmation_phrase,
    get_operation,
)
from app.services.repair.action_catalog import MODIFYING_ENV
from app.services.repair.preflight import REQUIRED_ASSERTIONS

SERIAL = "TEST123"
ASSERTIONS = {key: True for key in REQUIRED_ASSERTIONS}

FIELDS = {
    "manufacturer": "Tecno",
    "model": "CK8",
    "codename": "ck8",
    "build_fingerprint": "TECNO/CK8/GL:13/ABC:user/release-keys",
    "android_version": "13",
    "security_patch_level": "2026-11-05",
    "hardware_revision": "mt6789",
    "soc": "mt6789",
    "region": "GLOBAL",
    "battery_level_percent": 85,
}


def _field(name, value):
    return {"name": name, "value": value, "status": "detected", "source": "test"}


class FakeRepairRunner:
    """Explicit test double; no real ADB/Fastboot process is ever started."""

    def __init__(self, responses=None, fail_keys=None, unlocked="yes"):
        self.responses = responses or {}
        self.fail_keys = set(fail_keys or [])
        self.unlocked = unlocked
        self.calls = []

    def locate(self, executable):
        return True

    def run(self, executable, args, timeout=None):
        key = (str(executable), tuple(str(arg) for arg in args))
        self.calls.append(key)
        if key in self.fail_keys:
            return CommandResult(1, "failed token=abcdefghijklmnop", "error password=hunter2")
        if key in self.responses:
            return self.responses[key]
        if executable == "fastboot" and any("getvar:unlocked" in str(arg) for arg in args):
            return CommandResult(0, f"unlocked: {self.unlocked}", "")
        return CommandResult(0, "ok: alice@example.com", "")


class FakeDiagnostics:
    """Returns synthetic Phase 8 sessions without touching a device."""

    def __init__(self, sessions, mode="device"):
        self.sessions = {int(item["id"]): dict(item) for item in sessions}
        self.mode = mode

    def get_session(self, session_id):
        item = self.sessions.get(int(session_id))
        return dict(item) if item else None

    def list_devices(self):
        return {
            "devices": [{"serial": SERIAL, "mode": self.mode, "interface": "usb"}],
            "capabilities": {"adb": True, "fastboot": True},
            "errors": [],
        }

    def link_session(self, session_id, repair_record_id):
        item = self.sessions[int(session_id)]
        item["repair_record_id"] = int(repair_record_id)
        return self.get_session(session_id)


def create_repair(db_path, reference):
    with session_scope(db_path) as session:
        repair = RepairRecord(reference=reference, device_identifier=mask_identifier(SERIAL), status="open")
        session.add(repair)
        session.flush()
        return repair.id


def create_session(db_path, repair_id, findings=None, tests=None):
    data = {
        "status": "completed",
        "device": {
            "serial": mask_identifier(SERIAL),
            "fields": {key: _field(key, value) for key, value in FIELDS.items()},
        },
        "findings": findings or [],
        "tests": tests or [],
    }
    with session_scope(db_path) as session:
        row = DiagnosticSession(
            device_serial_masked=mask_identifier(SERIAL),
            connection_mode="adb",
            repair_record_id=repair_id,
            status="completed",
            result_json="{}",
        )
        session.add(row)
        session.flush()
        data["id"] = row.id
        data["repair_record_id"] = repair_id
        data["created_at"] = row.created_at.isoformat()
        row.result_json = json.dumps(data, ensure_ascii=False)
    return data


def make_firmware(db_path, tmp_path, package_format=FirmwareFormat.IMG, model="CK8",
                  classification=SourceClassification.OEM):
    suffix = ".zip" if package_format in {FirmwareFormat.ZIP, FirmwareFormat.OTA} else ".img"
    path = tmp_path / f"phase9-firmware{suffix}"
    path.write_bytes(b"phase9 firmware payload")
    sha256 = hashlib.sha256(path.read_bytes()).hexdigest()
    md5 = hashlib.md5(path.read_bytes()).hexdigest()
    metadata = FirmwareMetadata(
        manufacturer="Tecno", exact_model=model, codename="ck8",
        hardware_revision="mt6789", chipset_manufacturer="MediaTek", chipset_model="mt6789",
        android_version="13", security_patch_level="2026-11-05",
        build_fingerprint=FIELDS["build_fingerprint"], region="GLOBAL",
    )
    identification = FormatIdentification(format=package_format, confidence="high")
    integrity = IntegrityResult(
        sha256=sha256, md5=md5, file_size=path.stat().st_size,
        hash_calculated=True, hash_matched_reference=True,
        archive_status=ArchiveStatus.VALID, signature_status=SignatureStatus.VERIFIED,
        contents=["boot.img"], partitions=["boot.img"],
    )
    firmware = FirmwareWorkspaceService(db_path)
    package = firmware.repository.add(
        path, metadata, identification, integrity,
        source_classification=classification,
    )
    return firmware, package


def make_service(db_path, sessions, firmware, runner, mode="device", allow=True):
    environ = {MODIFYING_ENV: "1"} if allow else {}
    gateway = RepairCommandGateway(runner=runner, environ=environ)
    service = RepairWorkspaceService(
        db_path,
        diagnostics=FakeDiagnostics(sessions, mode=mode),
        firmware=firmware,
        command_gateway=gateway,
        environ=environ,
    )
    return service


def _client(port, method, path, body=None):
    request = urllib.request.Request(
        f"http://127.0.0.1:{port}{path}",
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_catalog_rejects_arbitrary_operations_and_unconfirmed_execution():
    with pytest.raises(RepairOperationError):
        get_operation("adb shell rm -rf /data")

    operation = get_operation("device.reboot_recovery")
    assert operation.build_args(SERIAL) == ("-s", SERIAL, "reboot", "recovery")

    runner = FakeRepairRunner()
    blocked = RepairCommandGateway(runner=runner, environ={})
    with pytest.raises(ModifyingActionsDisabled):
        blocked.execute(
            operation.id, SERIAL,
            proof={"confirmed": True, "confirmation_id": 1, "digest": "x"},
        )

    allowed = RepairCommandGateway(runner=runner, environ={MODIFYING_ENV: "1"})
    with pytest.raises(RepairOperationError):
        allowed.execute(operation.id, SERIAL, proof=None)
    outcome = allowed.execute(
        operation.id, SERIAL,
        proof={"confirmed": True, "confirmation_id": 1, "digest": "x"},
    )
    assert outcome.ok
    assert runner.calls[-1] == ("adb", ("-s", SERIAL, "reboot", "recovery"))
    with pytest.raises(RepairOperationError):
        allowed.read_fastboot_var(SERIAL, "all")


def test_full_repair_workflow_is_audited_and_redacted(tmp_path):
    db_path = tmp_path / "repair.sqlite3"
    init_db(db_path)
    repair_id = create_repair(db_path, "REP-9-A")
    before = create_session(
        db_path, repair_id,
        findings=[{"finding_id": "battery.level.low", "severity": "warning"}],
        tests=[{"key": "battery.level", "status": "failed"}],
    )
    after = create_session(
        db_path, repair_id,
        findings=[],
        tests=[{"key": "battery.level", "status": "pass"}],
    )
    firmware = FirmwareWorkspaceService(db_path)
    runner = FakeRepairRunner()
    service = make_service(db_path, [before, after], firmware, runner)

    plan = service.create_plan(
        repair_id, before["id"], SERIAL,
        [{"operation_id": "device.reboot_recovery"}],
    )
    preflight = service.run_preflight(plan["id"], SERIAL, ASSERTIONS)
    assert preflight["status"] == "pass"
    assert all(item["status"] == "pass" for item in preflight["checks"])

    confirmation = service.record_confirmation(
        plan["id"], confirmation_phrase(plan["id"]), warnings_acknowledged=True
    )
    assert confirmation["status"] == "active"
    with pytest.raises(ValueError, match="typed confirmation"):
        service.record_confirmation(plan["id"], "CONFIRM REPAIR 999", warnings_acknowledged=True)

    detail = service.execute_plan(plan["id"], confirmation["id"], SERIAL)
    assert detail["plan"]["status"] == "awaiting_verification"
    assert detail["steps"][0]["status"] == "succeeded"
    assert detail["steps"][0]["command"]["args"][-2:] == ["reboot", "recovery"]
    assert SERIAL not in detail["steps"][0]["command"]["args"]
    assert "[EMAIL_REDACTED]" in detail["steps"][0]["result"]["stdout"]
    with pytest.raises(ValueError, match="already been executed"):
        service.execute_plan(plan["id"], confirmation["id"], SERIAL)

    verification = service.verify_plan(plan["id"], after["id"])
    assert verification["verdict"] == "passed"
    assert verification["summary"]["advisory_only"] is True

    html = service.export_report(plan["id"], "html")
    pdf = service.export_report(plan["id"], "pdf")
    html_text = Path(html["path"]).read_text(encoding="utf-8")
    assert SERIAL not in html_text
    assert "[EMAIL_REDACTED]" in html_text
    assert Path(pdf["path"]).read_bytes().startswith(b"%PDF-1.4")
    assert html["checksum_sha256"] and pdf["checksum_sha256"]

    actions = {event["action"] for event in AuditService(db_path).recent(200)}
    assert {
        "repair.plan_created", "repair.preflight_completed", "repair.confirmation_recorded",
        "repair.execution_started", "repair.step_completed", "repair.execution_completed",
        "repair.verification_recorded", "repair.report_exported",
    } <= actions
    assert "hunter2" not in json.dumps(AuditService(db_path).recent(200))


def test_firmware_flash_is_bound_to_repository_package_and_partition(tmp_path):
    db_path = tmp_path / "repair.sqlite3"
    init_db(db_path)
    repair_id = create_repair(db_path, "REP-9-FW")
    before = create_session(db_path, repair_id)
    firmware, package = make_firmware(db_path, tmp_path)
    runner = FakeRepairRunner()
    service = make_service(db_path, [before], firmware, runner, mode="fastboot")

    plan = service.create_plan(
        repair_id, before["id"], SERIAL,
        [{"operation_id": "firmware.flash_partition", "partition": "boot"}],
        firmware_package_id=package["id"],
    )
    preflight = service.run_preflight(plan["id"], SERIAL, ASSERTIONS)
    assert preflight["status"] == "pass", preflight["blockers"]
    bootloader_check = next(item for item in preflight["checks"] if item["name"] == "bootloader_unlock_state")
    assert bootloader_check["status"] == "pass"
    confirmation = service.record_confirmation(
        plan["id"], confirmation_phrase(plan["id"]), warnings_acknowledged=True
    )
    detail = service.execute_plan(plan["id"], confirmation["id"], SERIAL)

    expected_args = ("-s", SERIAL, "flash", "boot", package["file_path"])
    assert ("fastboot", expected_args) in runner.calls
    step = detail["steps"][0]
    assert step["command"]["args"][-2:] == ["boot", "phase9-firmware.img"]
    assert package["file_path"] not in json.dumps(step["command"])
    assert SERIAL not in json.dumps(step["command"])
    assert step["command_digest"]
    assert service.latest_preflight(plan["id"])["firmware_snapshot"]["sha256"] == package["sha256"]


def test_firmware_preflight_blocks_locked_bootloader_and_mismatched_device(tmp_path):
    db_path = tmp_path / "repair.sqlite3"
    init_db(db_path)
    repair_id = create_repair(db_path, "REP-9-BLOCK")
    before = create_session(db_path, repair_id)
    firmware, package = make_firmware(db_path, tmp_path)

    locked = make_service(
        db_path, [before], firmware, FakeRepairRunner(unlocked="no"), mode="fastboot"
    )
    plan = locked.create_plan(
        repair_id, before["id"], SERIAL,
        [{"operation_id": "firmware.flash_partition", "partition": "boot"}],
        firmware_package_id=package["id"],
    )
    result = locked.run_preflight(plan["id"], SERIAL, ASSERTIONS)
    assert result["status"] == "blocked"
    assert any("Bootloader is locked" in item for item in result["blockers"])

    missing_assertion = make_service(
        db_path, [before], firmware, FakeRepairRunner(), mode="fastboot"
    )
    partial = dict(ASSERTIONS)
    partial["frp_clear"] = False
    blocked = missing_assertion.run_preflight(plan["id"], SERIAL, partial)
    assert blocked["status"] == "blocked"
    assert any("assertions" in item.lower() for item in blocked["blockers"])

    mismatch_dir = tmp_path / "mismatch"
    mismatch_dir.mkdir(exist_ok=True)
    mismatched_firmware, mismatched_package = make_firmware(
        db_path, mismatch_dir, model="OTHER"
    )
    mismatch_service = make_service(
        db_path, [before], mismatched_firmware, FakeRepairRunner(), mode="fastboot"
    )
    mismatch_plan = mismatch_service.create_plan(
        repair_id, before["id"], SERIAL,
        [{"operation_id": "firmware.flash_partition", "partition": "boot"}],
        firmware_package_id=mismatched_package["id"],
    )
    mismatch_result = mismatch_service.run_preflight(mismatch_plan["id"], SERIAL, ASSERTIONS)
    assert mismatch_result["status"] == "blocked"
    assert any("incompatible" in item.lower() for item in mismatch_result["blockers"])


def test_failed_step_records_rollback_and_prevents_automatic_retry(tmp_path):
    db_path = tmp_path / "repair.sqlite3"
    init_db(db_path)
    repair_id = create_repair(db_path, "REP-9-ROLLBACK")
    before = create_session(db_path, repair_id)
    firmware, package = make_firmware(db_path, tmp_path)
    failing_args = ("-s", SERIAL, "flash", "boot", package["file_path"])
    runner = FakeRepairRunner(fail_keys=[("fastboot", failing_args)])
    service = make_service(db_path, [before], firmware, runner, mode="fastboot")

    plan = service.create_plan(
        repair_id, before["id"], SERIAL,
        [{"operation_id": "firmware.flash_partition", "partition": "boot"}],
        firmware_package_id=package["id"],
    )
    preflight = service.run_preflight(plan["id"], SERIAL, ASSERTIONS)
    assert preflight["status"] == "pass"
    confirmation = service.record_confirmation(
        plan["id"], confirmation_phrase(plan["id"]), warnings_acknowledged=True
    )
    detail = service.execute_plan(plan["id"], confirmation["id"], SERIAL)

    assert detail["plan"]["status"] == "failed"
    assert detail["steps"][0]["status"] == "failed"
    assert detail["steps"][0]["rollback_attempted"] is True
    assert detail["rollbacks"][0]["operation_id"] == "device.fastboot_reboot"
    assert detail["rollbacks"][0]["status"] == "succeeded"
    assert ("fastboot", ("-s", SERIAL, "reboot")) in runner.calls
    assert "hunter2" not in json.dumps(detail)
    with pytest.raises(ValueError, match="terminal status"):
        service.execute_plan(plan["id"], confirmation["id"], SERIAL)


def test_api_repair_routes_block_execution_without_environment_opt_in(tmp_path):
    db_path = tmp_path / "repair.sqlite3"
    init_db(db_path)
    repair_id = create_repair(db_path, "REP-9-API")
    before = create_session(db_path, repair_id)
    firmware = FirmwareWorkspaceService(db_path)
    runner = FakeRepairRunner()
    service = make_service(
        db_path, [before], firmware, runner, mode="device", allow=False
    )
    server = build_server("127.0.0.1", 0, db_path, diagnostics=service.diagnostics, repair=service)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    port = server.server_address[1]
    fixture = SimpleNamespace(service=service, before=before, repair_id=repair_id)
    try:
        status, capabilities = _client(port, "GET", "/api/repair/capabilities")
        assert status == 200 and capabilities["modifying_allowed"] is False

        status, plan = _client(port, "POST", "/api/repair/plan", {
            "repair_record_id": fixture.repair_id,
            "diagnostic_session_id": fixture.before["id"],
            "serial": SERIAL,
            "actions": [{"operation_id": "device.reboot_recovery"}],
        })
        assert status == 201
        status, preflight = _client(port, "POST", "/api/repair/preflight", {
            "plan_id": plan["id"], "serial": SERIAL, "assertions": ASSERTIONS,
        })
        assert status == 201 and preflight["status"] == "pass"
        status, confirmation = _client(port, "POST", "/api/repair/confirm", {
            "plan_id": plan["id"],
            "confirmation_text": confirmation_phrase(plan["id"]),
            "warnings_acknowledged": True,
        })
        assert status == 201
        status, error = _client(port, "POST", "/api/repair/execute", {
            "plan_id": plan["id"], "confirmation_id": confirmation["id"], "serial": SERIAL,
        })
        assert status == 400 and "disabled" in error["error"].lower()
        assert not runner.calls

        status, detail = _client(port, "GET", f"/api/repair/plan/{plan['id']}")
        assert status == 200 and detail["plan"]["status"] == "confirmed"
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=5)
