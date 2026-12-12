"""Phase 11 facade used by the API, browser UI and desktop workspace."""

from app import __version__
from app.core.database import init_db

from .admin_audit_service import AdminAuditService
from .auth_service import AuthService
from .backup_restore_service import BackupRestoreService
from .deployment_readiness import DeploymentReadinessService
from .email_accounts import EmailAccountService
from .rbac_service import RBACService, normalise_role
from .secure_settings_service import SecureSettingsService
from .user_admin_service import UserAdminService

PHASE11_TO_PHASE10_ROLE = {
    "administrator": "qa_lead",
    "technician": "technician",
    "qa_reviewer": "qa_reviewer",
    "qa_lead": "qa_lead",
    "compliance": "compliance",
    "auditor": "compliance",
    "system": "qa_lead",
}


class SecurityWorkspaceService:
    """Cohesive interface for security, administration and backup operations."""

    def __init__(self, db_path=None):
        self.db_path = db_path
        init_db(db_path)
        self.audit = AdminAuditService(db_path)
        self.rbac = RBACService(db_path)
        self.settings = SecureSettingsService(db_path, audit=self.audit, rbac=self.rbac)
        self.auth = AuthService(
            db_path, audit=self.audit, rbac=self.rbac, settings=self.settings
        )
        self.email_accounts = EmailAccountService(db_path, auth=self.auth, audit=self.audit)
        self.users = UserAdminService(
            db_path, audit=self.audit, auth=self.auth, rbac=self.rbac
        )
        self.backups = BackupRestoreService(
            db_path, audit=self.audit, rbac=self.rbac, settings=self.settings
        )
        self.readiness = DeploymentReadinessService(db_path)

    def capabilities(self):
        auth_status = self.auth.status()
        return {
            "service": "security",
            "version": "phase11",
            "app_version": __version__,
            "auth_mode": auth_status["auth_mode"],
            "bootstrap_required": auth_status["bootstrap_allowed"],
            "roles": [item["role"] for item in self.rbac.list_roles()],
            "device_modification": "disabled",
            "imei_tracking": "not_implemented",
            "backup": self.backups.capabilities(),
            "password_algorithm": auth_status["password_algorithm"],
            "session_token_storage": auth_status["session_token_storage"],
        }

    def auth_status(self):
        return self.auth.status()

    def bootstrap_admin(self, **kwargs):
        return self.auth.bootstrap_admin(**kwargs)

    def login(self, username, password):
        return self.auth.login(username, password)

    def register_email_account(self, **kwargs):
        return self.email_accounts.register(**kwargs)

    def verify_email_account(self, **kwargs):
        return self.email_accounts.verify(**kwargs)

    def logout(self, token, **kwargs):
        return self.auth.logout(token, **kwargs)

    def change_password(self, token, current_password, new_password):
        return self.auth.change_password(token, current_password, new_password)

    def resolve(self, *, token=None, role=None, actor=None, permission=None,
                allow_legacy=True):
        return self.auth.resolve(
            token=token, role=role, actor=actor,
            permission=permission, allow_legacy=allow_legacy,
        )

    def permissions(self, **kwargs):
        """Return the caller's canonical identity and effective permissions."""
        identity = self.resolve(**kwargs)
        return {
            **identity,
            "permissions": self.rbac.permissions_for(identity["role"]),
        }

    def phase10_identity(self, *, token=None, role=None, actor=None,
                         permission=None):
        """Translate an authenticated identity into Phase 10's role vocabulary."""
        identity = self.resolve(
            token=token, role=role, actor=actor, permission=permission
        )
        return {
            **identity,
            "phase10_role": PHASE11_TO_PHASE10_ROLE.get(
                identity["role"], "technician"
            ),
        }

    def list_users(self):
        return self.users.list_users()

    def create_user(self, **kwargs):
        return self.users.create_user(**kwargs)

    def set_user_role(self, user_id, new_role, **kwargs):
        return self.users.set_role(user_id, new_role, **kwargs)

    def set_user_active(self, user_id, *, is_active, **kwargs):
        return self.users.set_active(user_id, is_active=is_active, **kwargs)

    def reset_user_password(self, user_id, new_password, **kwargs):
        return self.users.reset_password(user_id, new_password, **kwargs)

    def list_roles(self):
        return self.rbac.list_roles()

    def set_role_permission(self, role, permission, *, enabled, **kwargs):
        return self.rbac.set_role_permission(
            role, permission, enabled=enabled, **kwargs
        )

    def list_settings(self):
        return self.settings.list_settings()

    def set_setting(self, key, value, **kwargs):
        return self.settings.set_setting(key, value, **kwargs)

    def secret_status(self):
        return self.settings.secret_status()

    def support_bundle(self, **kwargs):
        return self.settings.support_bundle(**kwargs)

    def health(self):
        return self.readiness.check()

    def audit_events(self, **kwargs):
        return self.audit.list_events(**kwargs)

    def verify_audit(self):
        return self.audit.verify_chain()

    def audit_annotation(self, event_id, correction, **kwargs):
        return self.audit.annotate(event_id, correction, **kwargs)

    def list_backups(self):
        return self.backups.list_backups()

    def create_backup(self, **kwargs):
        return self.backups.create_backup(**kwargs)

    def validate_backup(self, backup_id, **kwargs):
        return self.backups.validate_backup(backup_id, **kwargs)

    def restore_backup(self, backup_id, **kwargs):
        return self.backups.restore_backup(backup_id, **kwargs)

    def backup_capabilities(self):
        return self.backups.capabilities()

    def normalise_role(self, role):
        return normalise_role(role)


__all__ = ["PHASE11_TO_PHASE10_ROLE", "SecurityWorkspaceService"]
