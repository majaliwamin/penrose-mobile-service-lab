"""Phase 11 role-based access control policy and enforcement helpers.

Permissions are seeded into ``role_permissions`` on first use but can be
managed by an administrator. Legacy Phase 10 role strings remain accepted for
local installations that have not configured users yet; once users exist, a
valid session determines the role and request-body roles are ignored.
"""

from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import snippet

_READ = {
    "diagnostics.view", "repair.view", "firmware.view", "qa.view",
    "analytics.view", "audit.view", "backup.view", "settings.view",
    "user.view", "pilot.view", "release.view",
}

_TECHNICIAN = _READ | {
    "diagnostics.run", "repair.workflow", "qa.review", "case.feedback",
    "pilot.run",
}

_QA_REVIEWER = _READ | {
    "diagnostics.run", "repair.workflow", "qa.review", "qa.signoff",
    "qa.defect", "qa.reopen", "qa.report", "case.feedback",
    "pilot.run", "pilot.signoff",
}

_QA_LEAD = _QA_REVIEWER | {
    "qa.override", "compliance.export", "analytics.drilldown", "user.view",
    "release.prepare",
}

_COMPLIANCE = _READ | {
    "compliance.export", "analytics.drilldown", "audit.view",
}

_AUDITOR = _READ | {"audit.view"}

_ADMINISTRATOR = set().union(
    _READ, _TECHNICIAN, _QA_REVIEWER, _QA_LEAD, _COMPLIANCE, _AUDITOR,
    {
        "diagnostics.run", "repair.workflow", "repair.modify", "firmware.manage",
        "qa.review", "qa.signoff", "qa.defect", "qa.reopen", "qa.override",
        "qa.report", "case.feedback", "case.index", "compliance.export",
        "analytics.view", "analytics.drilldown", "audit.view", "user.view",
        "user.manage", "settings.view", "settings.write", "backup.view",
        "backup.create", "backup.validate", "backup.restore", "support.bundle",
        "pilot.run", "pilot.signoff", "release.prepare",
        "maintenance.view", "maintenance.run",
    },
)

DEFAULT_ROLE_PERMISSIONS = {
    "administrator": sorted(_ADMINISTRATOR),
    "technician": sorted(_TECHNICIAN),
    "qa_reviewer": sorted(_QA_REVIEWER),
    "qa_lead": sorted(_QA_LEAD),
    "compliance": sorted(_COMPLIANCE),
    "auditor": sorted(_AUDITOR),
    "system": sorted(_ADMINISTRATOR),
}

DESCRIPTION = {
    "diagnostics.view": "View stored diagnostic sessions and reports.",
    "diagnostics.run": "Run read-only diagnostic collections.",
    "repair.view": "View repair plans and records.",
    "repair.workflow": "Create plans, run preflight, confirm, execute safe steps and verify.",
    "repair.modify": "Permit named modifying repair operations when the process opt-in is also enabled.",
    "firmware.view": "View the local firmware repository.",
    "firmware.manage": "Import and manage firmware metadata.",
    "qa.view": "View QA reviews and checklists.",
    "qa.review": "Execute QA reviews and checklist items.",
    "qa.signoff": "Record QA signoffs.",
    "qa.defect": "Create and resolve QA defects.",
    "qa.reopen": "Reopen QA reviews.",
    "qa.override": "Approve explicit QA overrides.",
    "qa.report": "Export QA reports.",
    "case.feedback": "Index cases and record case-intelligence feedback.",
    "case.index": "Build case-index records.",
    "compliance.export": "Generate compliance packages.",
    "analytics.view": "View operational analytics.",
    "analytics.drilldown": "Drill into case-level analytics records.",
    "audit.view": "View security and compliance audit events.",
    "user.view": "View local users and roles.",
    "user.manage": "Create, edit, disable and reset local users.",
    "settings.view": "View application settings and secret status.",
    "settings.write": "Change application settings.",
    "backup.view": "View backup history and manifests.",
    "backup.create": "Create backups.",
    "backup.validate": "Validate backup integrity.",
    "backup.restore": "Restore a validated backup after explicit confirmation.",
    "support.bundle": "Export a redacted support bundle.",
    "pilot.view": "View pilot validation plans, runs, blockers and limitations.",
    "pilot.run": "Create validation plans/runs, record evidence and triage feedback.",
    "pilot.signoff": "Sign off validation runs with an explicit summary and risks.",
    "release.view": "View release-candidate gates, manifests and reported blockers.",
    "release.prepare": "Waive blockers and generate release-candidate manifests/exports.",
    "maintenance.view": "View local maintenance job configuration and run history.",
    "maintenance.run": "Configure, enable, disable and run local maintenance/retention jobs.",
}

LEGACY_ROLE_MAP = {
    "technician": "technician",
    "qa_reviewer": "qa_reviewer",
    "qa_lead": "qa_lead",
    "compliance": "compliance",
    "administrator": "administrator",
    "admin": "administrator",
    "auditor": "auditor",
    "read-only": "auditor",
    "readonly": "auditor",
}


def normalise_role(role):
    """Map a stored or legacy role string to a canonical Phase 11 role."""
    value = snippet(role or "", 40).strip().lower()
    if not value:
        return "technician"
    return LEGACY_ROLE_MAP.get(value, value)


class RBACService:
    """Seed, read and enforce role permissions."""

    def __init__(self, db_path=None):
        self.db_path = db_path

    def ensure_defaults(self):
        with session_scope(self.db_path) as session:
            from app.models.security import RolePermission

            existing = {
                (row.role, row.permission)
                for row in session.query(RolePermission.role, RolePermission.permission).all()
            }
            added = 0
            for role, permissions in DEFAULT_ROLE_PERMISSIONS.items():
                for permission in permissions:
                    key = (role, permission)
                    if key not in existing:
                        session.add(RolePermission(
                            role=role,
                            permission=permission,
                            description=DESCRIPTION.get(permission, ""),
                        ))
                        added += 1
        return added

    def permissions_for(self, role):
        canonical = normalise_role(role)
        with get_session(self.db_path) as session:
            from app.models.security import RolePermission

            rows = (
                session.query(RolePermission.permission)
                .filter_by(role=canonical)
                .all()
            )
        if rows:
            return sorted({row[0] for row in rows})
        return list(DEFAULT_ROLE_PERMISSIONS.get(canonical, []))

    def has_permission(self, role, permission):
        return permission in set(self.permissions_for(role))

    def require(self, role, permission):
        canonical = normalise_role(role)
        if not self.has_permission(canonical, permission):
            raise PermissionError(
                f"role '{canonical}' is not permitted to {permission}"
            )
        return True

    def list_roles(self):
        self.ensure_defaults()
        return [
            {"role": role, "permissions": self.permissions_for(role)}
            for role in sorted(DEFAULT_ROLE_PERMISSIONS)
        ]

    def list_roles_by_name(self):
        return sorted(DEFAULT_ROLE_PERMISSIONS)

    def set_role_permission(self, role, permission, *, enabled, actor="local-user",
                            actor_role="administrator"):
        self.require(actor_role, "user.manage")
        canonical = normalise_role(role)
        if canonical not in DEFAULT_ROLE_PERMISSIONS:
            raise ValueError(f"unknown role '{canonical}'")
        permission = snippet(permission or "", 80).strip()
        if permission not in DESCRIPTION:
            raise ValueError(f"unknown permission '{permission}'")
        self.ensure_defaults()
        from .admin_audit_service import AdminAuditService

        with session_scope(self.db_path) as session:
            from app.models.security import RolePermission

            row = (
                session.query(RolePermission)
                .filter_by(role=canonical, permission=permission)
                .first()
            )
            if enabled and row is None:
                session.add(RolePermission(
                    role=canonical, permission=permission,
                    description=DESCRIPTION[permission],
                ))
                previous, current = "absent", "granted"
            elif not enabled and row is not None:
                session.delete(row)
                previous, current = "granted", "absent"
            else:
                previous = current = "granted" if row else "absent"
        AdminAuditService(self.db_path).record(
            "security.role_permission_changed",
            actor=actor,
            role=actor_role,
            target_type="role",
            target_id=canonical,
            outcome="updated",
            evidence_ref=f"role:{canonical}",
            permission=permission,
            previous=previous,
            current=current,
        )
        return {"role": canonical, "permission": permission, "status": current}


__all__ = ["DEFAULT_ROLE_PERMISSIONS", "DESCRIPTION", "RBACService", "normalise_role"]
