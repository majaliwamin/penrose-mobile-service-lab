"""Application settings with masked secret references and redacted support bundles."""

import json
import os
import re
from datetime import UTC, datetime
from pathlib import Path

from app import __version__
from app.core.config import data_dir, log_dir
from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import redact_text, redact_value, snippet

from .rbac_service import RBACService, normalise_role

DEFAULT_SETTINGS = {
    "security.session_ttl_minutes": {
        "value": 480,
        "description": "Local session lifetime in minutes; used when creating new sessions.",
        "is_secret_ref": False,
    },
    "security.max_failed_attempts": {
        "value": 5,
        "description": "Failed logins before temporary account lockout.",
        "is_secret_ref": False,
    },
    "security.lockout_minutes": {
        "value": 15,
        "description": "Temporary lockout duration in minutes.",
        "is_secret_ref": False,
    },
    "backup.include_reports": {
        "value": True,
        "description": "Include redacted report/export artifacts in backup packages.",
        "is_secret_ref": False,
    },
    "privacy.redaction_enabled": {
        "value": True,
        "description": "Redaction policy is mandatory and cannot be disabled.",
        "is_secret_ref": False,
    },
    "secret.adb_path_env": {
        "value": "ADB_PATH",
        "description": "Environment variable name for the ADB executable; value is never stored.",
        "is_secret_ref": True,
    },
    "secret.fastboot_path_env": {
        "value": "FASTBOOT_PATH",
        "description": "Environment variable name for the Fastboot executable; value is never stored.",
        "is_secret_ref": True,
    },
}

_SECRET_REF_RE = re.compile(r"^[A-Z][A-Z0-9_]{1,78}$")


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _now():
    return datetime.now(UTC)


def _slug(value):
    text = re.sub(r"[^A-Za-z0-9_.-]+", "-", str(value or "")).strip("-")
    return text or "admin"


class SecureSettingsService:
    """Store non-secret settings and secret *references* only."""

    def __init__(self, db_path=None, audit=None, rbac=None):
        self.db_path = db_path
        self.audit = audit
        self.rbac = rbac or RBACService(db_path)
        self.data_dir = Path(db_path).parent if db_path else data_dir()

    def ensure_defaults(self):
        from app.models.security import AppSetting

        added = 0
        now = _now()
        with session_scope(self.db_path) as session:
            known = {row[0] for row in session.query(AppSetting.key).all()}
            for key, spec in DEFAULT_SETTINGS.items():
                if key in known:
                    continue
                session.add(AppSetting(
                    key=key,
                    value_json=_dumps(spec["value"]),
                    description=spec["description"],
                    is_secret_ref=spec["is_secret_ref"],
                    updated_by="system",
                    created_at=now,
                    updated_at=now,
                ))
                added += 1
        return added

    def list_settings(self):
        self.rbac.require("administrator", "settings.view")
        self.ensure_defaults()
        from app.models.security import AppSetting

        with get_session(self.db_path) as session:
            rows = session.query(AppSetting).order_by(AppSetting.key).all()
            return [row.to_dict() for row in rows]

    def get_number(self, key, default):
        from app.models.security import AppSetting

        with get_session(self.db_path) as session:
            row = session.query(AppSetting).filter_by(key=key).first()
            if row is None:
                return default
            try:
                value = json.loads(row.value_json)
            except (TypeError, ValueError):
                return default
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            return default
        return value

    def get_bool(self, key, default):
        from app.models.security import AppSetting

        with get_session(self.db_path) as session:
            row = session.query(AppSetting).filter_by(key=key).first()
            if row is None:
                return default
            try:
                value = json.loads(row.value_json)
            except (TypeError, ValueError):
                return default
        return bool(value) if isinstance(value, bool) else default

    def set_setting(self, key, value, *, actor="local-user", actor_role="administrator"):
        self.rbac.require(actor_role, "settings.write")
        key = snippet(key or "", 120).strip()
        if key not in DEFAULT_SETTINGS:
            raise ValueError(f"unknown setting '{key}'")
        spec = DEFAULT_SETTINGS[key]
        if key == "privacy.redaction_enabled" and not bool(value):
            raise ValueError("redaction is mandatory and cannot be disabled")
        if spec["is_secret_ref"]:
            ref = snippet(value or "", 120).strip()
            if ref and not _SECRET_REF_RE.fullmatch(ref):
                raise ValueError("secret setting must be an environment variable name")
            value = ref
        else:
            expected = type(spec["value"])
            if isinstance(spec["value"], bool):
                if not isinstance(value, bool):
                    raise ValueError("setting must be a boolean")  # noqa: TRY004 - API maps ValueError to HTTP 400
            elif expected in (int, float) and (isinstance(value, bool) or not isinstance(value, expected)):
                raise ValueError("setting must be numeric")
            elif expected is str and not isinstance(value, str):
                raise ValueError("setting must be a string")
        value = redact_value(value) if isinstance(value, str) else value
        self.ensure_defaults()
        from app.models.security import AppSetting

        with session_scope(self.db_path) as session:
            row = session.query(AppSetting).filter_by(key=key).first()
            previous = json.loads(row.value_json) if row.value_json else None
            row.value_json = _dumps(value)
            row.updated_by = snippet(actor or "local-user", 120)
            row.updated_at = _now()
            session.flush()
            result = row.to_dict()
        if self.audit is not None:
            self.audit.record(
                "security.setting_changed",
                actor=actor,
                role=normalise_role(actor_role),
                target_type="setting",
                target_id=key,
                outcome="updated",
                evidence_ref=f"setting:{key}",
                previous="[MASKED]" if spec["is_secret_ref"] else redact_value(previous),
                current="[MASKED]" if spec["is_secret_ref"] else redact_value(value),
            )
        return result

    def secret_status(self):
        self.rbac.require("administrator", "settings.view")
        status = []
        for key, spec in DEFAULT_SETTINGS.items():
            if not spec["is_secret_ref"]:
                continue
            from app.models.security import AppSetting

            with get_session(self.db_path) as session:
                row = session.query(AppSetting).filter_by(key=key).first()
            ref = json.loads(row.value_json) if row and row.value_json else spec["value"]
            status.append({
                "key": key,
                "reference": ref,
                "configured": bool(os.environ.get(str(ref))),
                "value": "[MASKED]",
            })
        return status

    def support_bundle(self, *, actor="local-user", actor_role="administrator"):
        self.rbac.require(actor_role, "support.bundle")
        from .admin_audit_service import AdminAuditService
        from .deployment_readiness import DeploymentReadinessService

        self.ensure_defaults()
        target_dir = self.data_dir / "support_bundles"
        target_dir.mkdir(parents=True, exist_ok=True)
        stamp = _now().strftime("%Y%m%dT%H%M%S%fZ")
        path = target_dir / f"support-{_slug(actor)}-{stamp}.json"
        log_tail = []
        try:
            lines = (log_dir() / "penrose.log").read_text(encoding="utf-8", errors="replace").splitlines()[-100:]
            log_tail = [redact_text(line) for line in lines]
        except OSError:
            log_tail = []
        bundle = {
            "bundle_type": "redacted_support_diagnostics",
            "generated_at": _now().isoformat(),
            "app_version": __version__,
            "readiness": DeploymentReadinessService(self.db_path).check(),
            "settings": self.list_settings(),
            "secret_status": self.secret_status(),
            "recent_security_audit": AdminAuditService(self.db_path).list_events(limit=50),
            "redacted_log_tail": log_tail,
            "privacy_note": (
                "Support bundle contains redacted metadata only. Passwords, raw tokens, "
                "secret values, IMEI/phone tracking data and personal media are excluded."
            ),
        }
        path.write_text(_dumps(bundle), encoding="utf-8")
        if self.audit is not None:
            self.audit.record(
                "security.support_bundle_exported",
                actor=actor,
                role=normalise_role(actor_role),
                target_type="support_bundle",
                target_id=path.name,
                outcome="exported",
                evidence_ref=str(path),
                redaction_applied=True,
            )
        return {"status": "exported", "path": str(path), "privacy_note": bundle["privacy_note"]}


__all__ = ["DEFAULT_SETTINGS", "SecureSettingsService"]
