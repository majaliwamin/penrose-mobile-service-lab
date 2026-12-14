from ui_utils import ui_source

"""Phase 14 pilot validation, feedback, readiness and packaging tests.

All tests use isolated SQLite files and synthetic evidence. No Android device,
ADB/Fastboot command, Wi-Fi target, flashing operation, network lookup or
external telemetry is used.
"""

import hashlib
import json
import re
import sqlite3
import threading
import tomllib
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from alembic.config import Config
from sqlalchemy import inspect

import app.api.server as server_module
from alembic import command
from app import __version__
from app.api.server import build_server
from app.core.database import init_db
from app.services.pilot import (
    DeploymentPackageService,
    FeedbackIncorporationService,
    PilotValidationService,
    ReleaseReadinessService,
)
from app.services.security import SecurityWorkspaceService
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.deployment_readiness import EXPECTED_ALEMBIC_HEAD

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "Phase14Password9!"
TECH_PASSWORD = "Phase14Technician9!"
ADMIN = {"actor": "admin", "role": "administrator", "auth_mode": "configured"}


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "phase14.sqlite3"
    init_db(path)
    return path


@pytest.fixture
def security(db_path):
    return SecurityWorkspaceService(db_path)


@pytest.fixture
def pilot(db_path, security):
    return PilotValidationService(db_path, audit=security.audit, rbac=security.rbac)


@pytest.fixture
def feedback(db_path, pilot, security):
    return FeedbackIncorporationService(
        db_path, audit=security.audit, rbac=security.rbac, validation=pilot
    )


@pytest.fixture
def release(db_path, security, pilot, feedback):
    return ReleaseReadinessService(
        db_path, security=security, validation=pilot, feedback=feedback,
        audit=security.audit, rbac=security.rbac,
    )


def stamp_head(db_path):
    with sqlite3.connect(db_path) as connection:
        connection.execute(
            "CREATE TABLE IF NOT EXISTS alembic_version (version_num VARCHAR(32) NOT NULL)"
        )
        connection.execute("DELETE FROM alembic_version")
        connection.execute(
            "INSERT INTO alembic_version (version_num) VALUES (?)", (EXPECTED_ALEMBIC_HEAD,)
        )


def request(base, path, payload=None, token=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path, data=data,
        method=method or ("POST" if data is not None else "GET"), headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def api(db_path):
    server = build_server("127.0.0.1", 0, db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


# --------------------------------------------------------------------- schema
def test_phase14_schema_is_additive_and_migration_follows_phase11(db_path):
    tables = set(inspect(init_db(db_path)).get_table_names())
    assert {
        "validation_plans", "validation_runs", "validation_items",
        "validation_evidence", "pilot_feedback_items", "feedback_dispositions",
        "release_blockers", "release_gate_results", "release_manifests",
        "known_limitations",
    } <= tables
    assert {
        "firmware_packages", "diagnostic_sessions", "security_users",
        "maintenance_jobs", "maintenance_runs",
    } <= tables
    assert "reason_redacted" in {
        column["name"] for column in inspect(init_db(db_path)).get_columns("validation_items")
    }
    migration = (ROOT / "alembic/versions/006_phase14_pilot_release.py").read_text(encoding="utf-8")
    assert 'revision = "006_phase14"' in migration
    assert 'down_revision = "005_phase11"' in migration
    assert "op.drop_column" not in migration and "op.alter_column" not in migration
    hardening = (ROOT / "alembic/versions/007_hardening_release_gaps.py").read_text(encoding="utf-8")
    assert 'revision = "007_hardening"' in hardening
    assert 'down_revision = "006_phase14"' in hardening


def test_alembic_upgrade_preserves_phase11_rows(tmp_path, monkeypatch):
    migration_dir = tmp_path / "migration"
    monkeypatch.setenv("PENROSE_DATA_DIR", str(migration_dir))
    config = Config(str(ROOT / "alembic.ini"))
    command.upgrade(config, "005_phase11")

    prior = AdminAuditService().record(
        "security.test_marker", actor="admin", role="administrator",
        target_type="test", target_id="preserve-me", outcome="recorded",
    )
    command.upgrade(config, "head")

    target = migration_dir / "firmware_repository.sqlite3"
    with sqlite3.connect(target) as connection:
        head = connection.execute(
            "SELECT version_num FROM alembic_version LIMIT 1"
        ).fetchone()[0]
        digest = connection.execute(
            "SELECT digest FROM security_audit_events WHERE id = ?", (prior["id"],)
        ).fetchone()[0]
        tables = {
            row[0] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert head == EXPECTED_ALEMBIC_HEAD
    assert digest == prior["digest"]
    assert {
        "firmware_packages", "diagnostic_sessions", "security_users",
        "validation_plans", "release_manifests",
    } <= tables


# ------------------------------------------------------------------ validation
def test_validation_plan_run_results_evidence_and_signoff(db_path, pilot, security):
    plan = pilot.create_plan(
        title="RC pilot", scope="release_candidate", release_candidate="0.11.0-rc1",
        template="release_candidate", description="contact tech@example.com",
        identity=ADMIN,
    )
    assert "tech@example.com" not in plan["description"]
    run = pilot.start_run(plan["id"], environment={"source": "test"}, identity=ADMIN)
    assert run["status"] == "in_progress"
    items = pilot.get_run(run["id"], ADMIN)["items"]
    assert items and all(item["status"] == "not_run" for item in items)

    for item in items:
        pilot.record_result(
            item["id"], status="pass",
            observed="checked local evidence", evidence_ref=f"test://{item['category']}",
            notes="contact tech@example.com", identity=ADMIN,
        )
    result = pilot.record_result(
        items[0]["id"], status="pass",
        observed="email tech@example.com IMEI 123456789012345",
        evidence_ref="test://redaction", identity=ADMIN,
    )
    assert "tech@example.com" not in result["observed"]
    assert "123456789012345" not in result["observed"]

    digest = hashlib.sha256(b"evidence").hexdigest()
    evidence = pilot.attach_evidence(
        run["id"], reference="evidence://smoke", sha256=digest,
        preview="token=secret@example.com", identity=ADMIN,
    )
    assert evidence["sha256"] == digest
    assert "secret@example.com" not in evidence["preview"]

    signed = pilot.sign_off(
        run["id"], summary="All checklist evidence passed.",
        unresolved_risks="Hardware pilot was not run in this environment.", identity=ADMIN,
    )
    assert signed["status"] == "passed" and signed["signed_off_at"]
    events = security.audit_events(limit=100)
    actions = {item["action"] for item in events}
    assert {
        "pilot.plan_created", "pilot.run_started", "pilot.result_recorded",
        "pilot.evidence_attached", "pilot.run_signed_off",
    } <= actions
    assert security.verify_audit()["status"] == "verified"


def test_validation_requires_evidence_and_signoff_follows_real_results(db_path, pilot):
    plan = pilot.create_plan(
        title="Blocked pilot", scope="pilot", release_candidate="0.11.0-rc1",
        identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    blocked = pilot.sign_off(
        run["id"], summary="No results recorded.", unresolved_risks="all items pending",
        identity=ADMIN,
    )
    assert blocked["status"] == "blocked"

    item = pilot.list_items(run_id=run["id"], identity=ADMIN)[0]
    with pytest.raises(ValueError):
        pilot.record_result(item["id"], status="pass", evidence_ref="", identity=ADMIN)
    with pytest.raises(ValueError):
        pilot.record_result(item["id"], status="unavailable", identity=ADMIN)
    failed = pilot.record_result(
        item["id"], status="fail", evidence_ref="test://failed", identity=ADMIN,
    )
    assert failed["status"] == "fail"
    signed = pilot.sign_off(
        run["id"], summary="One check failed.", unresolved_risks="defect remains",
        identity=ADMIN,
    )
    assert signed["status"] == "failed"


def test_validation_denies_unauthorised_roles(db_path, pilot):
    with pytest.raises(PermissionError):
        pilot.create_plan(
            title="Denied", scope="pilot", release_candidate="0.11.0-rc1",
            identity={"role": "auditor"},
        )
    with pytest.raises(ValueError):
        pilot.create_plan(
            title="Bad scope", scope="unknown", release_candidate="0.11.0-rc1",
            identity=ADMIN,
        )


# -------------------------------------------------------------------- feedback
def test_feedback_is_redacted_and_linked_to_validation_evidence(db_path, pilot, feedback):
    plan = pilot.create_plan(
        title="Feedback pilot", scope="pilot", release_candidate="0.11.0-rc1",
        identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    item = pilot.list_items(run_id=run["id"], identity=ADMIN)[0]

    entry = feedback.record_feedback(
        source_id="pilot-1", rating="defect", severity="high",
        note="contact reviewer@example.com about IMEI 123456789012345", identity=ADMIN,
    )
    assert "reviewer@example.com" not in entry["note"]
    assert "123456789012345" not in entry["note"]

    linked = feedback.link_feedback(
        entry["id"], disposition="incorporated", validation_item_id=item["id"],
        rationale="added regression check", regression_ref="test://regression",
        identity=ADMIN,
    )
    assert linked["disposition"] == "incorporated"
    assert feedback.list_feedback(identity=ADMIN)[0]["status"] == "incorporated"
    summary = feedback.evidence_summary()
    assert summary["pilot_feedback"] == 1 and summary["dispositions"] == 1


def test_feedback_link_denies_waiver_without_permission(db_path, pilot, feedback):
    with pytest.raises(PermissionError):
        feedback.link_feedback(
            1, disposition="incorporated", identity={"role": "technician"}
        )
    with pytest.raises(ValueError):
        feedback.record_feedback(source_id="", rating="helpful", identity=ADMIN)


# ------------------------------------------------------------------- readiness
def test_readiness_never_invents_missing_evidence(db_path, release):
    result = release.evaluate(ADMIN)
    statuses = {item["name"]: item["status"] for item in result["checks"]}
    assert statuses["migrations"] == "unavailable"
    assert statuses["hardware_pilot"] == "not_run"
    assert statuses["tests"] == "not_run"
    assert result["ready"] is False
    assert "hardware_pilot" in result["incomplete_checks"]
    with pytest.raises(PermissionError):
        release.evaluate({"role": "unrecognised"})


def test_readiness_uses_real_migration_backup_audit_and_test_evidence(
    db_path, security, pilot, release
):
    stamp_head(db_path)
    security.bootstrap_admin(username="admin", password=PASSWORD)
    backup = security.create_backup(label="rc", actor="admin", actor_role="administrator")
    validated = security.validate_backup(
        backup["id"], actor="admin", actor_role="administrator"
    )
    assert validated["status"] == "verified"

    plan = pilot.create_plan(
        title="Evidence plan", scope="release_candidate",
        release_candidate="0.11.0-rc1", template="release_candidate", identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    test_item = next(
        item for item in pilot.list_items(run_id=run["id"], identity=ADMIN)
        if item["category"] == "test"
    )
    pilot.record_result(
        test_item["id"], status="pass", evidence_ref="test://pytest",
        observed="python -m pytest -q passed with synthetic fixtures", identity=ADMIN,
    )

    result = release.evaluate(ADMIN)
    statuses = {item["name"]: item["status"] for item in result["checks"]}
    assert statuses["migrations"] == "pass"
    assert statuses["rbac_admin_bootstrap"] == "pass"
    assert statuses["backup_restore"] == "pass"
    assert statuses["audit_integrity"] == "pass"
    assert statuses["tests"] == "pass"
    assert statuses["hardware_pilot"] == "not_run"
    assert result["ready"] is False
    assert result["overall_status"] == "passed_with_warnings"


def test_blocker_waiver_is_warning_not_pass(db_path, pilot, release, security):
    blocker = pilot.create_blocker(
        title="Waived example", severity="high", rationale="documented",
        identity=ADMIN,
    )
    waived = pilot.waive_blocker(
        blocker["id"], justification="operator accepted for lab-only pilot",
        scope="local lab", identity=ADMIN,
    )
    assert waived["status"] == "waived" and waived["waiver_at"]
    result = release.evaluate(ADMIN)
    gate = next(item for item in result["checks"] if item["name"] == "blockers_waivers")
    assert gate["status"] == "warning"
    assert result["ready"] is False


# -------------------------------------------------------------------- packages
def test_manifest_and_exports_are_redacted_and_checksum_verified(
    db_path, security, pilot, feedback, release, isolated_data_dir
):
    stamp_head(db_path)
    security.bootstrap_admin(username="admin", password=PASSWORD)
    backup = security.create_backup(label="rc", actor="admin", actor_role="administrator")
    security.validate_backup(backup["id"], actor="admin", actor_role="administrator")
    plan = pilot.create_plan(
        title="Package plan", scope="release_candidate",
        release_candidate="0.11.0-rc1", template="release_candidate", identity=ADMIN,
    )
    run = pilot.start_run(plan["id"], identity=ADMIN)
    item = next(
        row for row in pilot.list_items(run_id=run["id"], identity=ADMIN)
        if row["category"] == "test"
    )
    pilot.record_result(
        item["id"], status="pass", evidence_ref="test://pytest", identity=ADMIN,
    )
    feedback.record_feedback(
        source_id="pilot-1", rating="relevant", note="reviewer@example.com", identity=ADMIN,
    )
    packages = DeploymentPackageService(
        db_path, readiness=release, validation=pilot, feedback=feedback,
        audit=security.audit, rbac=security.rbac,
    )

    result = packages.generate("rc@example.com", identity=ADMIN)
    assert len(result["files"]) == 4
    assert {item["format"] for item in result["files"]} == {"html", "pdf", "json", "csv"}
    for artifact in result["files"]:
        path = Path(artifact["path"])
        assert path.exists() and path.stat().st_size > 0
        assert hashlib.sha256(path.read_bytes()).hexdigest() == artifact["sha256"]
    assert "rc@example.com" not in json.dumps(result["document"])

    verified = packages.verify_package(result["id"], identity=ADMIN)
    assert verified["status"] == "pass" and not verified["issues"]

    html_path = Path(next(
        item["path"] for item in result["files"] if item["format"] == "html"
    ))
    html_path.write_text("tampered", encoding="utf-8")
    failed = packages.verify_package(result["id"], identity=ADMIN)
    assert failed["status"] == "fail" and any("html" in issue for issue in failed["issues"])


def test_manifest_generation_requires_release_permission(db_path, release):
    with pytest.raises(PermissionError):
        release.generate_manifest("denied", identity={"role": "technician"})


# ------------------------------------------------------------------------- API
def test_api_phase14_routes_enforce_rbac_and_ignore_body_role(api):
    status, index = request(api, "/")
    assert status == 200
    assert any(item.startswith("GET /api/pilot") for item in index["endpoints"])
    status, payload = request(api, "/api/auth/bootstrap", {"username": "admin", "password": PASSWORD})
    admin_token = payload["token"]
    status, payload = request(api, "/api/admin/users", {
        "username": "tech", "password": TECH_PASSWORD, "role": "technician",
    }, token=admin_token)
    assert status == 201
    status, payload = request(api, "/api/auth/login", {
        "username": "tech", "password": TECH_PASSWORD,
    })
    tech_token = payload["token"]

    status, payload = request(api, "/api/pilot/capabilities", token=tech_token)
    assert status == 200 and payload["version"] == "phase14"
    status, plan = request(api, "/api/pilot/plans", {
        "title": "API plan", "scope": "pilot", "release_candidate": "0.11.0-rc1",
    }, token=tech_token)
    assert status == 201
    status, payload = request(api, f"/api/pilot/plans/{plan['id']}/runs", {}, token=tech_token)
    assert status == 201
    status, payload = request(api, "/api/pilot/manifests", {
        "label": "spoofed", "role": "administrator", "actor": "admin",
    }, token=tech_token)
    assert status == 403  # body role is ignored; technician lacks release.prepare
    status, denied_audit = request(api, "/api/pilot/audit?limit=50", token=tech_token)
    assert status == 200
    blocked = next(
        item for item in denied_audit["events"]
        if item["action"] == "release.blocked"
        and item["target_id"] == "/api/pilot/manifests"
    )
    assert blocked["role"] == "technician" and blocked["actor"] != "admin"
    status, payload = request(api, "/api/pilot/manifests", {
        "label": "admin manifest",
    }, token=admin_token)
    assert status == 201
    status, payload = request(api, "/api/pilot/audit?limit=50", token=tech_token)
    assert status == 200
    assert any(item["action"].startswith(("pilot.", "release.")) for item in payload["events"])


def test_api_pilot_requires_admin_before_bootstrap(api):
    status, payload = request(api, "/api/pilot")
    assert status == 403
    assert "administrator role is required" in payload["error"]
    status, payload = request(api, "/api/pilot", None, method="GET")
    assert status == 403
    assert server_module.__version__ == __version__


# -------------------------------------------------------------------------- UI
def test_pilot_ui_is_integrated_and_evidence_only():
    html = ui_source()
    assert 'data-goto="pilot"' in html and 'id="pilot"' in html
    for selector in (
        "pilot-plan-create", "pilot-run-start", "pilot-result-save", "pilot-evidence-add",
        "pilot-signoff-submit", "pilot-feedback-link", "pilot-blocker-waive",
        "pilot-readiness-evaluate", "pilot-manifest-create", "pilot-package-create",
        "pilot-package-verify", "pilot-audit-load",
    ):
        assert f'id="{selector}"' in html
    assert "/api/pilot" in html and "X-Session-Token" in html
    assert 'data-permission="release.prepare"' in html
    assert "<iframe" not in html.lower()
    assert 'rel="icon" href="data:,"' in html
    assert "}).catch(pilotLoadError);" not in html
    assert re.search(r">\s*(?:248|220)\s*<", html) is None
    for value in ("88.7%", "32.3%", "14:32", "SM-A14 (A145F)"):
        assert value not in html, f"screenshot value {value!r} leaked into the UI"


def test_windows_packaging_assets_and_package_data_exist():
    for relative in (
        "scripts/launch_api.ps1", "scripts/launch_api.cmd", "scripts/run_tests.ps1",
        "MANIFEST.in", "docs/PHASE14_RELEASE_CANDIDATE.md",
    ):
        assert (ROOT / relative).is_file(), relative
    manifest = (ROOT / "MANIFEST.in").read_text(encoding="utf-8")
    assert "app/api/static" in manifest
    pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    package_data = pyproject["tool"]["setuptools"]["package-data"]
    assert "static/*.html" in package_data["app.api"]
    assert "static/*.css" in package_data["app.api"]
    assert "static/*.js" in package_data["app.api"]
    assert "rules.json" in package_data["app.services.diagnostics"]
