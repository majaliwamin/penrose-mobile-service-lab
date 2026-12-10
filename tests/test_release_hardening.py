"""Release-gap hardening tests with synthetic, explicitly labelled evidence.

No Android device, wireless target, Bluetooth adapter, bench instrument, signing
key or external network service is used. All hardware-dependent states remain
not_run/unavailable unless a synthetic checklist result is recorded.
"""

import hashlib
import importlib.util
import json
import os
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from app import __version__
from app.api.server import build_server
from app.core.database import init_db
from app.services.diagnostics.instruments import (
    InstrumentAdapter,
    InstrumentManager,
    InstrumentReading,
)
from app.services.maintenance import MaintenanceService
from app.services.pilot.common import build_identity
from app.services.pilot.manifest_signing import (
    UNSIGNED,
    ManifestSigningService,
    document_without_signature,
)
from app.services.pilot.pilot_validation_service import (
    ANDROID_HARDWARE_TEMPLATE,
    HARDWARE_CHECKLIST_INSTRUCTIONS,
    HARDWARE_REQUIRED_CASE_TYPES,
    PilotValidationError,
    PilotValidationService,
)
from app.services.pilot.release_readiness_service import ReleaseReadinessService
from app.services.security import SecurityWorkspaceService

ROOT = Path(__file__).resolve().parents[1]
ADMIN = {"actor": "admin", "role": "administrator", "auth_mode": "configured"}


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "hardening.sqlite3"
    init_db(path)
    return path


class StubAdapter(InstrumentAdapter):
    driver = "stub_driver"
    id_prefix = "stub"
    kind = "stub"
    capability = "test_capability"

    def __init__(self, available=False):
        self.available = available

    def driver_available(self):
        return self.available

    def discover(self):
        return []

    def connect(self, instrument_id):
        raise AssertionError("tests must not open an instrument")

    def read(self, instrument_id, metric):
        return InstrumentReading(instrument_id, metric, None, "", "unsupported",
                                 reason="No reading is simulated in tests.")


def request(base, path, payload=None, token=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(base + path, data=data, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


# ------------------------------------------------------------------- versioning
def test_version_and_build_identity_are_rc1():
    from app.services.security.deployment_readiness import EXPECTED_ALEMBIC_HEAD

    assert __version__ == "0.11.0-rc1"
    assert 'version = "0.11.0-rc1"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    assert EXPECTED_ALEMBIC_HEAD == "009_phase23_instruments"
    identity = build_identity()
    assert identity["app_version"] == identity["release_candidate"] == "0.11.0-rc1"
    assert identity["build_id"]
    assert identity["commit_hash"] and identity["commit_reason"]


def test_desktop_entrypoint_has_friendly_missing_pyside6_behavior(monkeypatch, capsys):
    import app.main as desktop

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert desktop.main(["--check"]) == 3
    out = capsys.readouterr().out
    assert "version: 0.11.0-rc1" in out
    assert "PySide6 is not installed" in out
    assert "python -m pip install PySide6" in out
    assert desktop.main(["--version"]) == 0
    assert capsys.readouterr().out.strip() == "0.11.0-rc1"


# --------------------------------------------------------------------- hardware
@pytest.fixture
def pilot(db_path):
    return PilotValidationService(db_path)


def test_hardware_template_requires_complete_real_evidence(pilot):
    assert len(HARDWARE_CHECKLIST_INSTRUCTIONS) == len(HARDWARE_REQUIRED_CASE_TYPES) == 8
    assert {item["case_type"] for item in HARDWARE_CHECKLIST_INSTRUCTIONS} == set(
        HARDWARE_REQUIRED_CASE_TYPES
    )
    assert all(item["windows_steps"] and item["required_tools"]
               for item in HARDWARE_CHECKLIST_INSTRUCTIONS)

    plan = pilot.create_plan(
        title="Synthetic hardware checklist", scope="pilot",
        release_candidate="0.11.0-rc1", template=ANDROID_HARDWARE_TEMPLATE,
        identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    items = pilot.get_run(run["id"], ADMIN)["items"]
    assert {item["case_type"] for item in items} == set(HARDWARE_REQUIRED_CASE_TYPES)
    assert all(item["status"] == "not_run" for item in items)

    first = items[0]
    with pytest.raises(PilotValidationError, match="scope/environment"):
        pilot.record_result(
            first["id"], status="pass", evidence_ref="synthetic://usb",
            identity=ADMIN,
        )
    with pytest.raises(PilotValidationError, match="reason"):
        pilot.record_result(
            first["id"], status="unavailable", limitations="no real device",
            environment={"scope": "lab"}, identity=ADMIN,
        )


def test_hardware_gate_cannot_pass_from_partial_or_unavailable_evidence(
    db_path, pilot
):
    security = SecurityWorkspaceService(db_path)
    release = ReleaseReadinessService(
        db_path, security=security, validation=pilot,
        audit=security.audit, rbac=security.rbac,
    )
    plan = pilot.create_plan(
        title="Synthetic hardware gate", scope="pilot",
        release_candidate="0.11.0-rc1", template=ANDROID_HARDWARE_TEMPLATE,
        identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    items = pilot.get_run(run["id"], ADMIN)["items"]

    def hardware_gate():
        return next(
            item for item in release.evaluate(ADMIN, audit_event=False)["checks"]
            if item["name"] == "hardware_pilot"
        )

    assert hardware_gate()["status"] == "not_run"
    pilot.record_result(
        items[0]["id"], status="pass", evidence_ref="synthetic://usb",
        environment={"scope": "lab"}, identity=ADMIN,
    )
    assert hardware_gate()["status"] == "warning"

    for item in items[1:]:
        pilot.record_result(
            item["id"], status="unavailable", evidence_ref="synthetic://absent",
            reason="No physical device in this environment.",
            limitations="Not physically validated.",
            environment={"scope": "lab"}, identity=ADMIN,
        )
    assert hardware_gate()["status"] == "unavailable"


def test_hardware_gate_passes_only_with_all_eight_synthetic_pass_results(
    db_path, pilot
):
    security = SecurityWorkspaceService(db_path)
    release = ReleaseReadinessService(
        db_path, security=security, validation=pilot,
        audit=security.audit, rbac=security.rbac,
    )
    plan = pilot.create_plan(
        title="Complete synthetic hardware gate", scope="pilot",
        release_candidate="0.11.0-rc1", template=ANDROID_HARDWARE_TEMPLATE,
        identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    for item in pilot.get_run(run["id"], ADMIN)["items"]:
        pilot.record_result(
            item["id"], status="pass", evidence_ref="synthetic://hardware",
            observed="Synthetic test fixture; not physical hardware evidence.",
            environment={"scope": "synthetic-test"}, identity=ADMIN,
        )
    gate = next(
        item for item in release.evaluate(ADMIN, audit_event=False)["checks"]
        if item["name"] == "hardware_pilot"
    )
    assert gate["status"] == "pass"


# ---------------------------------------------------------------------- signing
def test_manifest_signing_is_unsigned_by_default_and_masks_key(monkeypatch):
    monkeypatch.delenv("PENROSE_RELEASE_HMAC_KEY", raising=False)
    monkeypatch.delenv("PENROSE_RELEASE_HMAC_ENV", raising=False)
    signer = ManifestSigningService()
    assert signer.status()["status"] == UNSIGNED
    assert signer.sign({"a": 1})["status"] == UNSIGNED

    configured = ManifestSigningService(resolver=lambda name: "super-secret-key")
    status = configured.status()
    assert status["status"] == "configured"
    assert status["key_ref"] == "PENROSE_RELEASE_HMAC_KEY"
    assert status["key_value"] == "[MASKED]"
    assert "super-secret-key" not in json.dumps(status)

    signature = configured.sign({"format": "test", "checksum_sha256": "a" * 64})
    assert signature["status"] == "signed"
    assert "super-secret-key" not in json.dumps(signature)
    assert configured.verify({"format": "test", "checksum_sha256": "a" * 64}, signature)[
        "verified"
    ] is True
    tampered = configured.verify({"format": "test", "checksum_sha256": "b" * 64}, signature)
    assert tampered["status"] == "failed" and tampered["verified"] is False
    assert "super-secret-key" not in json.dumps(tampered)


def test_document_without_signature_excludes_volatile_fields():
    document = {"a": 1, "signature": {"signature": "x"}, "checksum_sha256": "y"}
    assert document_without_signature(document) == {"a": 1}
    assert document["signature"] == {"signature": "x"}


# ------------------------------------------------------------------- instruments
def test_instrument_capabilities_are_honest_and_do_not_simulate_readings():
    unavailable = InstrumentManager([StubAdapter(False)])
    capability = unavailable.capabilities()[0]
    assert capability["status"] == "unavailable"
    assert capability["driver_status"] == "unavailable"
    assert capability["protocol_status"] == "unsupported"
    assert capability["physical_validation"] == "not_run"

    available = InstrumentManager([StubAdapter(True)])
    assert available.capabilities()[0]["status"] == "available"
    assert available.capabilities()[0]["physical_validation"] == "not_run"
    reading = available.read("stub:1", "voltage")
    assert reading.status == "unsupported" and reading.value is None
    assert InstrumentManager([]).adapters == []


# ------------------------------------------------------------------ maintenance
@pytest.fixture
def maintenance(db_path):
    return MaintenanceService(db_path)


def test_maintenance_jobs_are_rbac_gated_audited_and_scoped(
    db_path, isolated_data_dir, maintenance
):
    with pytest.raises(PermissionError):
        maintenance.list_jobs({"role": "technician"})

    job = maintenance.create_job(
        name="rc-cleanup", scope="release_packages", retention_days=7,
        interval_hours=12, identity=ADMIN,
    )
    assert job["enabled"] is False and job["dry_run_default"] is True
    assert job["next_run_at"]
    listed = maintenance.list_jobs(ADMIN)
    assert [item["name"] for item in listed] == ["rc-cleanup"]
    assert maintenance.capabilities()["execution_model"].startswith("In-process scheduler only")

    old = isolated_data_dir / "release_packages" / "old-artifact.txt"
    old.parent.mkdir(parents=True, exist_ok=True)
    old.write_text("old evidence", encoding="utf-8")
    stale = time.time() - 20 * 86400
    os.utime(old, (stale, stale))

    preview = maintenance.preview(job["id"], identity=ADMIN)
    assert preview["status"] == "success" and preview["mode"] == "dry_run"
    assert preview["scanned"] == 1 and preview["deleted"] == 0
    assert old.exists()

    applied = maintenance.run_now(job["id"], dry_run=False, identity=ADMIN)
    assert applied["status"] == "success" and applied["mode"] == "apply"
    assert applied["deleted"] == 1 and not old.exists()

    enabled = maintenance.set_enabled(job["id"], enabled=True, identity=ADMIN)
    assert enabled["enabled"] is True
    history = maintenance.list_history(job_id=job["id"], identity=ADMIN)
    assert [item["mode"] for item in history] == ["apply", "dry_run"]

    audit = SecurityWorkspaceService(db_path).audit_events(limit=200)
    actions = {item["action"] for item in audit}
    assert {
        "maintenance.job_created", "maintenance.run_started",
        "maintenance.run_completed", "maintenance.job_enabled",
    } <= actions
    assert all("secret" not in json.dumps(item).lower() for item in history)


def test_maintenance_run_is_skipped_when_another_run_holds_the_lock(
    maintenance, monkeypatch
):
    job = maintenance.create_job(
        name="locked", scope="logs", identity=ADMIN,
    )
    lock = maintenance._lock_for(job["id"])
    assert lock.acquire(blocking=False)
    try:
        result = maintenance.run_now(job["id"], dry_run=True, identity=ADMIN)
        assert result["status"] == "skipped"
        assert result["reason"] == "another_run_active"
    finally:
        lock.release()


def test_maintenance_failure_is_redacted_and_non_destructive(
    maintenance, isolated_data_dir, monkeypatch
):
    job = maintenance.create_job(name="failing-job", scope="logs", identity=ADMIN)
    secret = "HardeningSecret9!"

    def boom(*_args, **_kwargs):
        raise RuntimeError(f"secret={secret}")

    monkeypatch.setattr(maintenance, "_candidates", boom)
    result = maintenance.run_now(job["id"], dry_run=True, identity=ADMIN)
    assert result["status"] == "failed"
    assert "RuntimeError" in result["error"]
    assert secret not in json.dumps(result)

    missing = maintenance.run_now(999999, dry_run=True, identity=ADMIN)
    assert missing["status"] == "failed"
    assert "999999" in missing["error"]
    with pytest.raises(ValueError):
        maintenance.create_job(
            name="escape", scope="../outside", identity=ADMIN,
        )
    assert not (isolated_data_dir.parent / "outside").exists()


def test_api_maintenance_and_signature_routes_enforce_rbac(db_path):
    server = build_server("127.0.0.1", 0, db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        status, payload = request(base, "/api/maintenance")
        assert status == 403

        status, payload = request(base, "/api/auth/bootstrap", {
            "username": "admin", "password": "HardeningPassword9!",
        })
        assert status == 201
        admin_token = payload["token"]
        status, _ = request(base, "/api/admin/users", {
            "username": "tech", "password": "HardeningTech9!", "role": "technician",
        }, token=admin_token)
        assert status == 201
        status, payload = request(base, "/api/auth/login", {
            "username": "tech", "password": "HardeningTech9!",
        })
        tech_token = payload["token"]

        status, payload = request(base, "/api/maintenance", token=tech_token)
        assert status == 403
        status, payload = request(base, "/api/maintenance", token=admin_token)
        assert status == 200
        assert payload["capabilities"]["scheduler"]["running"] is False
        assert payload["capabilities"]["execution_model"].startswith("In-process scheduler only")

        status, job = request(base, "/api/maintenance/jobs", {
            "name": "api-job", "scope": "logs", "retention_days": 3,
        }, token=tech_token)
        assert status == 403
        status, job = request(base, "/api/maintenance/jobs", {
            "name": "api-job", "scope": "logs", "retention_days": 3,
        }, token=admin_token)
        assert status == 201
        status, preview = request(base, f"/api/maintenance/jobs/{job['id']}/preview", {},
                                  token=admin_token)
        assert status == 200 and preview["mode"] == "dry_run"

        status, signing = request(base, "/api/pilot/signature", token=admin_token)
        assert status == 200
        assert signing["status"] == UNSIGNED
        assert signing["key_value"] == ""
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_ui_exposes_hardware_signing_maintenance_and_about():
    html = (ROOT / "app/api/static/index.html").read_text(encoding="utf-8")
    for selector in (
        "pilot-hardware-load", "pilot-hardware-instructions", "pilot-result-reason",
        "pilot-result-environment", "pilot-signing-load", "pilot-signing-status",
        "maint-job-create", "maint-job-preview", "maint-job-run", "maint-capabilities",
        "about-load", "about-version", "about-signing", "about-instruments",
        "about-scheduler",
    ):
        assert f'id="{selector}"' in html
    for tab in ("maintenance", "about"):
        assert f'data-goto="{tab}"' in html and f'id="{tab}"' in html
    assert f'value="{ANDROID_HARDWARE_TEMPLATE}"' in html
    assert "X-Session-Token" in html
    assert "}).catch(pilotLoadError);" not in html


def test_artifact_checklist_tool_reports_no_signing_configuration(monkeypatch):
    monkeypatch.delenv("PENROSE_CODE_SIGN_COMMAND", raising=False)
    monkeypatch.delenv("PENROSE_CODE_SIGN_CERT_REF", raising=False)
    spec = importlib.util.spec_from_file_location(
        "build_release_artifacts", ROOT / "tools" / "build_release_artifacts.py"
    )
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    status = module.code_signing_status(sign_requested=False, artifacts=[])
    assert status["status"] == "not_configured"
    assert status["command_configured"] is False
    assert "No PENROSE_CODE_SIGN_COMMAND is configured" in status["reason"]
    assert all((ROOT / relative).is_file() for relative in module.SOURCE_ARTIFACTS)
    digest = module.sha256_file(ROOT / "README.md")
    assert digest == hashlib.sha256((ROOT / "README.md").read_bytes()).hexdigest()
