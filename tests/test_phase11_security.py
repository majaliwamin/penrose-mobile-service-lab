from ui_utils import ui_source

"""Phase 11 security, RBAC, administration and backup tests.

All fixtures are synthetic SQLite databases and all security actions are local.
No Android device, ADB/Fastboot command, flashing operation or network lookup is
used. Passwords and session tokens in tests are throwaway values that never
leave the test process.
"""

import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from sqlalchemy import inspect

import app.api.server as server_module
from app import __version__
from app.api.server import build_server
from app.core.database import get_session, init_db, session_scope
from app.services.security import SecurityWorkspaceService
from app.services.security.admin_audit_service import GENESIS, AdminAuditService
from app.services.security.auth_service import (
    DEFAULT_ITERATIONS,
    MAX_FAILED_ATTEMPTS,
    PASSWORD_ALGORITHM,
    PBKDF2_ALGORITHM,
    _token_hash,
)
from app.services.security.rbac_service import (
    DEFAULT_ROLE_PERMISSIONS,
    normalise_role,
)

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "CorrectHorseBattery9!"
OTHER_PASSWORD = "AnotherStrongPass9!"


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "phase11.sqlite3"
    init_db(path)
    return path


@pytest.fixture
def workspace(db_path):
    return SecurityWorkspaceService(db_path)


def request(base, path, payload=None, token=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method or ("POST" if data is not None else "GET"),
        headers=headers,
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
def test_phase11_schema_is_additive_and_version_bumped(db_path):
    engine = init_db(db_path)
    tables = set(inspect(engine).get_table_names())
    assert {
        "security_users", "auth_sessions", "role_permissions",
        "security_audit_events", "app_settings", "backup_records",
    } <= tables
    assert "firmware_packages" in tables and "diagnostic_sessions" in tables
    assert __version__ == "0.11.0-rc1"
    assert 'version = "0.11.0-rc1"' in (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    migration = (ROOT / "alembic" / "versions" / "005_phase11_security.py").read_text(
        encoding="utf-8"
    )
    assert 'revision = "005_phase11"' in migration
    assert 'down_revision = "004_phase10"' in migration


# ----------------------------------------------------------------- bootstrap
def test_bootstrap_first_admin_and_single_bootstrap(workspace):
    assert workspace.auth_status()["status"] == "bootstrap_required"
    assert workspace.auth_status()["bootstrap_allowed"] is True
    admin = workspace.bootstrap_admin(username="admin", password=PASSWORD)
    assert admin["role"] == "administrator"
    assert admin["is_active"] is True
    assert admin["token"]
    assert workspace.auth_status()["auth_mode"] == "authenticated"
    assert workspace.auth_status()["bootstrap_allowed"] is False
    with pytest.raises(PermissionError, match="bootstrap is only allowed"):
        workspace.bootstrap_admin(username="second", password=OTHER_PASSWORD)


def test_password_hash_is_salted_and_never_plaintext(db_path, workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    with get_session(db_path) as session:
        from app.models.security import SecurityUser

        row = session.query(SecurityUser).one()
        stored = row.password_hash
        salt = row.password_salt
    assert PASSWORD not in stored and PASSWORD not in salt
    assert stored.startswith("$argon2id$")
    assert row.password_iterations == 0
    assert re.fullmatch(r"[0-9a-f]{32}", salt)
    assert PASSWORD not in db_path.read_bytes().decode("utf-8", errors="ignore")


def test_legacy_pbkdf2_password_is_upgraded_after_successful_login(db_path, workspace):
    workspace.bootstrap_admin(username="legacy-admin", password=PASSWORD)
    salt = "ab" * 16
    digest = hashlib.pbkdf2_hmac(
        "sha256", PASSWORD.encode("utf-8"), bytes.fromhex(salt), DEFAULT_ITERATIONS
    ).hex()
    with session_scope(db_path) as session:
        from app.models.security import SecurityUser
        user = session.query(SecurityUser).filter_by(username="legacy-admin").one()
        user.password_hash = f"{PBKDF2_ALGORITHM}$" + digest
        user.password_salt = salt
        user.password_iterations = DEFAULT_ITERATIONS
    login = workspace.login("legacy-admin", PASSWORD)
    assert login["token"]
    with get_session(db_path) as session:
        from app.models.security import SecurityUser
        user = session.query(SecurityUser).filter_by(username="legacy-admin").one()
        assert user.password_hash.startswith("$argon2id$")
        assert user.password_iterations == 0
    assert workspace.login("legacy-admin", PASSWORD)["username"] == "legacy-admin"


def test_password_policy_rejects_short_values(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    with pytest.raises(ValueError, match="at least 12"):
        workspace.users.create_user(
            username="weak", password="short", actor="admin",
            actor_role="administrator",
        )


# ------------------------------------------------------------------- sessions
def test_login_failure_lockout_and_success(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    success = workspace.login("admin", PASSWORD)
    assert success["role"] == "administrator"
    assert success["expires_in_seconds"] > 0
    for _ in range(MAX_FAILED_ATTEMPTS):
        with pytest.raises(PermissionError):
            workspace.login("admin", "wrong-password-value")
    with pytest.raises(PermissionError, match="temporarily locked"):
        workspace.login("admin", PASSWORD)


def test_session_token_is_hashed_resolved_and_revocable(db_path, workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    token = workspace.login("admin", PASSWORD)["token"]
    with get_session(db_path) as session:
        from app.models.security import AuthSession

        hashes = [row.token_hash for row in session.query(AuthSession).all()]
    assert token not in hashes
    assert _token_hash(token) in hashes
    identity = workspace.resolve(token=token)
    assert identity["actor"] == "admin"
    assert identity["role"] == "administrator"
    assert identity["auth_mode"] == "authenticated"
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token="not-a-real-token")
    assert workspace.logout(token)["invalidated"] is True
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token=token)


def test_request_body_role_is_ignored_after_bootstrap(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    workspace.create_user(
        username="tech", password=OTHER_PASSWORD, role="technician",
        actor="admin", actor_role="administrator",
    )
    tech_token = workspace.login("tech", OTHER_PASSWORD)["token"]
    identity = workspace.resolve(token=tech_token, role="administrator", actor="admin")
    assert identity["role"] == "technician"
    assert identity["actor"] == "tech"
    with pytest.raises(PermissionError, match="not permitted"):
        workspace.resolve(token=tech_token, permission="user.manage")


def test_legacy_mode_before_bootstrap(workspace):
    identity = workspace.resolve(role="qa_lead", actor="local-technician")
    assert identity["auth_mode"] == "legacy_local"
    assert identity["role"] == "qa_lead"
    assert workspace.phase10_identity(role="technician")["phase10_role"] == "technician"
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    with pytest.raises(PermissionError, match="authentication is required"):
        workspace.resolve(role="administrator")


# ----------------------------------------------------------------------- rbac
def test_rbac_defaults_and_enforcement(workspace):
    roles = {item["role"]: item["permissions"] for item in workspace.list_roles()}
    assert set(roles) == set(DEFAULT_ROLE_PERMISSIONS)
    assert "user.manage" in roles["administrator"]
    assert "user.manage" not in roles["technician"]
    assert "qa.override" not in roles["qa_reviewer"]
    assert "qa.override" in roles["qa_lead"]
    assert normalise_role("admin") == "administrator"
    assert normalise_role("read-only") == "auditor"
    with pytest.raises(PermissionError):
        workspace.rbac.require("technician", "backup.restore")


def test_role_permission_change_is_audited(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    assert workspace.rbac.has_permission("technician", "user.manage") is False
    workspace.set_role_permission(
        "technician", "user.manage", enabled=True,
        actor="admin", actor_role="administrator",
    )
    assert workspace.rbac.has_permission("technician", "user.manage") is True
    workspace.set_role_permission(
        "technician", "user.manage", enabled=False,
        actor="admin", actor_role="administrator",
    )
    assert workspace.rbac.has_permission("technician", "user.manage") is False
    events = workspace.audit_events(action="role_permission_changed")
    assert len(events) == 2
    assert workspace.verify_audit()["status"] == "verified"


# ---------------------------------------------------------------- user admin
def test_user_lifecycle_and_last_admin_protection(workspace):
    admin = workspace.bootstrap_admin(username="admin", password=PASSWORD)
    user = workspace.create_user(
        username="tech", password=OTHER_PASSWORD, role="technician",
        actor="admin", actor_role="administrator",
    )
    assert user["role"] == "technician" and user["is_active"] is True
    assert workspace.set_user_role(
        user["id"], "qa_reviewer", actor="admin", actor_role="administrator"
    )["role"] == "qa_reviewer"
    assert workspace.set_user_active(
        user["id"], is_active=False, actor="admin", actor_role="administrator"
    )["is_active"] is False
    assert workspace.set_user_active(
        user["id"], is_active=True, actor="admin", actor_role="administrator"
    )["is_active"] is True
    with pytest.raises(PermissionError, match="last active administrator"):
        workspace.set_user_active(
            admin["id"], is_active=False, actor="admin", actor_role="administrator"
        )
    with pytest.raises(PermissionError, match="last active administrator"):
        workspace.set_user_role(
            admin["id"], "technician", actor="admin", actor_role="administrator"
        )
    result = workspace.reset_user_password(
        user["id"], "ResetPassword9!", actor="admin", actor_role="administrator"
    )
    assert result["sessions_invalidated"] >= 0
    assert workspace.login("tech", "ResetPassword9!")["role"] == "qa_reviewer"


def test_password_change_invalidates_all_sessions(workspace):
    admin = workspace.bootstrap_admin(username="admin", password=PASSWORD)
    token = admin["token"]
    other_token = workspace.login("admin", PASSWORD)["token"]
    result = workspace.change_password(token, PASSWORD, "ChangedPassword9!")
    assert result["sessions_invalidated"] >= 2
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token=token)
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token=other_token)
    assert workspace.login("admin", "ChangedPassword9!")["role"] == "administrator"


# ---------------------------------------------------------------------- audit
def test_audit_chain_verifies_and_detects_tampering(db_path, workspace):
    audit = AdminAuditService(db_path)
    assert audit.verify_chain()["status"] == "empty"
    first = audit.record("test.action", actor="admin", role="administrator",
                         outcome="created", evidence_ref="unit:1")
    assert first["prev_hash"] == GENESIS
    audit.record("test.action", actor="admin", role="administrator",
                 outcome="updated", evidence_ref="unit:2")
    annotated = audit.annotate(first["id"], "corrected label", actor="admin")
    assert annotated["action"] == "security.audit_annotation"
    assert len(audit.list_events()) == 3
    assert audit.verify_chain()["status"] == "verified"
    with session_scope(db_path) as session:
        from app.models.security import SecurityAuditEvent

        row = session.get(SecurityAuditEvent, first["id"])
        row.outcome = "tampered"
    result = audit.verify_chain()
    assert result["status"] == "failed"
    assert result["broken_event_id"] == first["id"]


def test_audit_never_stores_secrets_or_device_identifiers(db_path, workspace):
    audit = AdminAuditService(db_path)
    audit.record(
        "test.sensitive", actor="admin", role="administrator",
        password=PASSWORD, new_password=OTHER_PASSWORD,
        token="raw-session-token-value",
        note="Bearer abcdefghijklmnop imei=123456789012345 owner@example.com",
    )
    event = audit.list_events()[0]
    blob = json.dumps(event)
    assert PASSWORD not in blob and OTHER_PASSWORD not in blob
    assert "raw-session-token-value" not in blob
    assert "123456789012345" not in blob and "owner@example.com" not in blob
    assert event["details"]["password"] == "[REDACTED]"
    assert event["details"]["token"] == "[REDACTED]"


# ------------------------------------------------------------------- settings
def test_secure_settings_mask_secrets_and_require_redaction(workspace):
    settings = workspace.list_settings()
    assert any(item["key"] == "privacy.redaction_enabled" and item["value"] is True
               for item in settings)
    secrets = workspace.secret_status()
    assert secrets and all(item["value"] == "[MASKED]" for item in secrets)
    with pytest.raises(ValueError, match="redaction is mandatory"):
        workspace.set_setting(
            "privacy.redaction_enabled", False,
            actor="admin", actor_role="administrator",
        )
    with pytest.raises(ValueError, match="environment variable name"):
        workspace.set_setting(
            "secret.adb_path_env", "C:\\Tools\\adb.exe",
            actor="admin", actor_role="administrator",
        )
    updated = workspace.set_setting(
        "secret.adb_path_env", "CUSTOM_ADB_PATH",
        actor="admin", actor_role="administrator",
    )
    assert updated["value"] == "[MASKED]"


def test_support_bundle_is_redacted_and_audited(db_path, workspace):
    admin = workspace.bootstrap_admin(username="admin", password=PASSWORD)
    result = workspace.support_bundle(actor="admin", actor_role="administrator")
    bundle = Path(result["path"])
    assert bundle.is_file()
    text = bundle.read_text(encoding="utf-8")
    assert PASSWORD not in text
    assert admin["token"] not in text
    assert "redacted_support_diagnostics" in text
    assert workspace.audit_events(action="support_bundle_exported")


# -------------------------------------------------------------- backup/restore
def test_backup_manifest_checksums_and_validate(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    backup = workspace.create_backup(
        label="unit backup", actor="admin", actor_role="administrator"
    )
    assert backup["status"] == "created"
    package = Path(backup["package_path"])
    assert (package / "manifest.json").is_file()
    assert (package / "database.sqlite3").is_file()
    manifest = json.loads((package / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["format"] == "penrose-backup-manifest-v1"
    assert "database.sqlite3" in {entry["path"] for entry in manifest["files"]}
    stored = hashlib.sha256((package / "manifest.json").read_bytes()).hexdigest()
    assert stored == backup["checksum_sha256"]
    validation = workspace.validate_backup(
        backup["id"], actor="admin", actor_role="administrator"
    )
    assert validation["status"] == "verified"
    assert validation["checked_files"] >= 2
    caps = workspace.backup_capabilities()
    assert caps["device_modification"] == "disabled"
    assert "plaintext credentials and secret values" in caps["excluded"]


def test_backup_tampering_blocks_restore_without_touching_live_data(db_path, workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    backup = workspace.create_backup(
        label="tamper target", actor="admin", actor_role="administrator"
    )
    package = Path(backup["package_path"])
    (package / "database.sqlite3").write_bytes(b"corrupted-content")
    validation = workspace.validate_backup(
        backup["id"], actor="admin", actor_role="administrator"
    )
    assert validation["status"] == "failed"
    assert any("checksum mismatch" in issue for issue in validation["issues"])
    blocked = workspace.restore_backup(
        backup["id"], confirm=True, actor="admin", actor_role="administrator"
    )
    assert blocked["status"] == "blocked"
    assert blocked["live_data_modified"] is False
    assert db_path.stat().st_size > 0


def test_restore_requires_confirmation_creates_safety_backup_and_is_audited(
    db_path, workspace
):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    before = workspace.create_backup(
        label="before change", actor="admin", actor_role="administrator"
    )
    unconfirmed = workspace.restore_backup(
        before["id"], confirm=False, actor="admin", actor_role="administrator"
    )
    assert unconfirmed["status"] == "blocked"
    assert unconfirmed["live_data_modified"] is False
    restored = workspace.restore_backup(
        before["id"], confirm=True, actor="admin", actor_role="administrator"
    )
    assert restored["status"] == "restored"
    assert restored["safety_backup_id"] is not None
    assert restored["live_data_modified"] is True
    events = workspace.audit_events(action="backup.restored")
    assert events and events[0]["actor"] == "admin"
    assert events[0]["evidence_ref"] == before["package_path"]
    assert workspace.verify_audit()["status"] == "verified"


def test_readiness_reports_windows_compatible_checks(workspace):
    health = workspace.health()
    assert health["status"] == "ready"
    assert health["app_version"] == __version__
    names = {item["name"] for item in health["checks"]}
    assert {"python", "sqlalchemy", "alembic", "PySide6", "data_dir_writable"} <= names
    assert any(item["name"] == "repair_modifying_opt_in" and item["status"] == "pass"
               for item in health["checks"])


def test_capabilities_declare_no_tracking_or_device_modification(workspace):
    caps = workspace.capabilities()
    assert caps["version"] == "phase11"
    assert caps["imei_tracking"] == "not_implemented"
    assert caps["device_modification"] == "disabled"
    assert caps["password_algorithm"] == PASSWORD_ALGORITHM
    assert caps["session_token_storage"] == "sha256_digest_only"


# ------------------------------------------------------------------- API layer
def test_api_security_routes_and_bootstrap_flow(api):
    status, payload = request(api, "/")
    assert status == 200 and payload["version"] == "0.11.0-rc1"
    security_routes = [
        item for item in payload["endpoints"]
        if "/api/admin/" in item or "/api/auth/" in item or "/api/security/" in item
    ]
    assert len(security_routes) >= 24
    status, payload = request(api, "/api/security/capabilities")
    assert status == 200 and payload["bootstrap_required"] is True
    status, _ = request(api, "/api/admin/users")
    assert status == 403
    status, payload = request(api, "/api/auth/bootstrap", {
        "username": "admin", "password": PASSWORD,
    })
    token = payload["token"]
    assert status == 201 and payload["role"] == "administrator"
    status, payload = request(api, "/api/admin/users", token=token)
    assert status == 200 and len(payload) == 1
    status, payload = request(api, "/api/admin/users", {
        "username": "tech", "password": OTHER_PASSWORD, "role": "technician",
    }, token=token)
    assert status == 201 and payload["role"] == "technician"
    status, payload = request(api, "/api/admin/audit/verify", token=token)
    assert status == 200 and payload["status"] == "verified"


def test_api_enforces_rbac_and_ignores_body_role(api):
    status, payload = request(api, "/api/auth/bootstrap", {
        "username": "admin", "password": PASSWORD,
    })
    admin_token = payload["token"]
    request(api, "/api/admin/users", {
        "username": "tech", "password": OTHER_PASSWORD, "role": "technician",
    }, token=admin_token)
    status, payload = request(api, "/api/auth/login", {
        "username": "tech", "password": OTHER_PASSWORD,
    })
    tech_token = payload["token"]
    status, _ = request(api, "/api/admin/users", {
        "username": "sneaky", "password": "SneakyPassword9!", "role": "technician",
    }, token=tech_token)
    assert status == 403
    status, payload = request(api, "/api/admin/roles", token=tech_token)
    assert status == 200  # read access is granted to technicians
    status, _ = request(api, "/api/admin/backups", {
        "label": "technician backup",
    }, token=tech_token)
    assert status == 403


def test_api_backup_and_restore_require_explicit_confirmation(api):
    status, payload = request(api, "/api/auth/bootstrap", {
        "username": "admin", "password": PASSWORD,
    })
    token = payload["token"]
    status, payload = request(api, "/api/admin/backups", {
        "label": "api backup",
    }, token=token)
    backup_id = payload["id"]
    assert status == 201
    status, payload = request(api, f"/api/admin/backups/{backup_id}/validate", {}, token=token)
    assert status == 200 and payload["status"] == "verified"
    status, payload = request(api, f"/api/admin/backups/{backup_id}/restore", {}, token=token)
    assert status == 200 and payload["status"] == "blocked"
    status, payload = request(api, f"/api/admin/backups/{backup_id}/restore", {
        "confirm": True,
    }, token=token)
    assert status == 200 and payload["status"] == "restored"


def test_api_quality_identity_uses_session_not_body_role(api):
    status, payload = request(api, "/api/auth/bootstrap", {
        "username": "admin", "password": PASSWORD,
    })
    admin_token = payload["token"]
    request(api, "/api/admin/users", {
        "username": "tech", "password": OTHER_PASSWORD, "role": "technician",
    }, token=admin_token)
    status, payload = request(api, "/api/auth/login", {
        "username": "tech", "password": OTHER_PASSWORD,
    })
    tech_token = payload["token"]
    status, _ = request(api, "/api/quality/analytics/drilldown", {
        "metric_key": "case_volume", "role": "qa_lead", "actor": "admin",
    }, token=tech_token)
    # A technician cannot drill down; the spoofed qa_lead body role is ignored.
    assert status == 403
    status, payload = request(api, "/api/quality/analytics/drilldown", {
        "metric_key": "case_volume", "role": "technician", "actor": "tech",
    }, token=admin_token)
    # The administrator is mapped to Phase 10's qa_lead despite the lower body
    # role, so the request succeeds.
    assert status == 200
    assert payload["status"] in {"insufficient_data", "no_matching_cases"}


# ------------------------------------------------------------- UX / readiness
def test_disabled_account_rejects_login_and_revokes_sessions(workspace):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    user = workspace.create_user(
        username="tech", password=OTHER_PASSWORD, role="technician",
        actor="admin", actor_role="administrator",
    )
    token = workspace.login("tech", OTHER_PASSWORD)["token"]
    workspace.set_user_active(
        user["id"], is_active=False, actor="admin", actor_role="administrator"
    )
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token=token)
    with pytest.raises(PermissionError, match="invalid credentials or disabled account"):
        workspace.login("tech", OTHER_PASSWORD)


def test_session_expiry_is_rejected(db_path, workspace):
    admin = workspace.bootstrap_admin(username="admin", password=PASSWORD)
    token = admin["token"]
    with session_scope(db_path) as session:
        from app.models.security import AuthSession

        row = session.query(AuthSession).filter_by(token_hash=_token_hash(token)).one()
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    with pytest.raises(PermissionError, match="session is invalid"):
        workspace.resolve(token=token)


def test_backup_blocks_on_insufficient_disk_space(workspace, monkeypatch):
    workspace.bootstrap_admin(username="admin", password=PASSWORD)
    usage = type("Usage", (), {"free": 1})()
    monkeypatch.setattr(
        "app.services.security.backup_restore_service.shutil.disk_usage",
        lambda path: usage,
    )
    with pytest.raises(OSError, match="insufficient disk space"):
        workspace.create_backup(
            label="no space", actor="admin", actor_role="administrator"
        )
    assert workspace.audit_events(action="backup.create_failed")


def test_api_permissions_endpoint_and_role_aware_ui(api):
    status, admin = request(api, "/api/auth/bootstrap", {
        "username": "admin", "password": PASSWORD,
    })
    admin_token = admin["token"]
    assert status == 201
    request(api, "/api/admin/users", {
        "username": "tech", "password": OTHER_PASSWORD, "role": "technician",
    }, token=admin_token)
    status, tech = request(api, "/api/auth/login", {
        "username": "tech", "password": OTHER_PASSWORD,
    })
    tech_token = tech["token"]
    assert status == 200
    status, admin_perms = request(api, "/api/auth/permissions", token=admin_token)
    assert status == 200 and "user.manage" in admin_perms["permissions"]
    status, tech_perms = request(api, "/api/auth/permissions", token=tech_token)
    assert status == 200
    assert tech_perms["role"] == "technician"
    assert "user.manage" not in tech_perms["permissions"]
    html = ui_source()
    assert 'id="sec-identity"' in html
    assert 'data-permission="user.manage"' in html
    assert 'data-permission="backup.restore"' in html
    assert "Session expired or signed out" in html


def test_startup_preflight_blocks_and_reports_failures(db_path, monkeypatch, capsys):
    def blocked(self):
        return {
            "status": "blocked",
            "blocking_checks": ["data_dir_writable"],
            "checks": [{
                "name": "data_dir_writable", "status": "fail", "detail": "read-only",
            }],
        }

    monkeypatch.setattr(server_module.SecurityWorkspaceService, "health", blocked)
    result = server_module.main(["--db-path", str(db_path)])
    assert result == 2
    error = capsys.readouterr().err
    assert "Startup preflight blocked" in error
    assert "data_dir_writable" in error
