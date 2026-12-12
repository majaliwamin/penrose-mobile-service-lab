"""Administrative user lifecycle management with last-admin protection."""

import secrets
from datetime import UTC, datetime

from app.core.database import get_session, session_scope
from app.core.redaction import snippet

from .auth_service import (
    DEFAULT_ITERATIONS,
    AuthService,
    _hash_password,
    _validate_password,
    _validate_username,
)
from .rbac_service import RBACService, normalise_role


class UserAdminService:
    """Create, edit, disable and reset local users; all changes are audited."""

    def __init__(self, db_path=None, audit=None, auth=None, rbac=None):
        self.db_path = db_path
        self.audit = audit
        self.auth = auth or AuthService(db_path, audit=audit, rbac=rbac)
        self.rbac = rbac or RBACService(db_path)

    def _require_admin(self, actor, actor_role):
        self.rbac.require(actor_role, "user.manage")
        return normalise_role(actor_role)

    def _record(self, action, **kwargs):
        if self.audit is not None:
            self.audit.record(action, **kwargs)

    def _active_admin_count(self, session):
        from app.models.security import SecurityUser

        return (
            session.query(SecurityUser)
            .filter_by(role="administrator", is_active=True)
            .count()
        )

    def list_users(self):
        self.rbac.require("administrator", "user.view")
        from app.models.security import SecurityUser

        with get_session(self.db_path) as session:
            rows = session.query(SecurityUser).order_by(SecurityUser.id).all()
            return [row.to_dict() for row in rows]

    def create_user(self, username, password, *, role="technician", display_name="",
                    actor="local-user", actor_role="administrator"):
        self._require_admin(actor, actor_role)
        from app.models.security import SecurityUser

        username = _validate_username(username)
        password = _validate_password(password)
        role = normalise_role(role)
        if role not in self.rbac.list_roles_by_name():
            raise ValueError(f"unknown role '{role}'")
        now = datetime.now(UTC)
        salt = secrets.token_hex(16)
        with session_scope(self.db_path) as session:
            if session.query(SecurityUser).filter_by(username=username).first():
                raise ValueError("username already exists")
            user = SecurityUser(
                username=username,
                display_name_redacted=snippet(display_name or username, 120),
                role=role,
                is_active=True,
                password_hash=_hash_password(password, salt, DEFAULT_ITERATIONS),
                password_salt=salt,
                password_iterations=0,
                created_at=now,
                updated_at=now,
                password_changed_at=now,
            )
            session.add(user)
            session.flush()
            result = user.to_dict()
        self._record(
            "security.user_created", actor=actor, role=actor_role,
            target_type="user", target_id=username, outcome="created",
            evidence_ref=f"user:{result['id']}", assigned_role=role,
            display_name=result["display_name"],
        )
        return result

    def set_role(self, user_id, new_role, *, actor="local-user", actor_role="administrator"):
        self._require_admin(actor, actor_role)
        from app.models.security import SecurityUser

        new_role = normalise_role(new_role)
        if new_role not in self.rbac.list_roles_by_name():
            raise ValueError(f"unknown role '{new_role}'")
        with session_scope(self.db_path) as session:
            user = session.get(SecurityUser, int(user_id))
            if user is None:
                raise ValueError("user not found")
            previous = user.role
            if (
                previous == "administrator" and new_role != "administrator"
                and user.is_active and self._active_admin_count(session) <= 1
            ):
                raise PermissionError("cannot remove the last active administrator")
            user.role = new_role
            user.updated_at = datetime.now(UTC)
            session.flush()
            result = user.to_dict()
        self._record(
            "security.user_role_changed", actor=actor, role=actor_role,
            target_type="user", target_id=result["username"], outcome="updated",
            evidence_ref=f"user:{result['id']}", previous_role=previous,
            new_role=new_role,
        )
        return result

    def set_active(self, user_id, *, is_active, actor="local-user", actor_role="administrator"):
        self._require_admin(actor, actor_role)
        from app.models.security import SecurityUser

        with session_scope(self.db_path) as session:
            user = session.get(SecurityUser, int(user_id))
            if user is None:
                raise ValueError("user not found")
            previous = bool(user.is_active)
            if (
                previous and not bool(is_active) and user.role == "administrator"
                and self._active_admin_count(session) <= 1
            ):
                raise PermissionError("cannot disable the last active administrator")
            user.is_active = bool(is_active)
            user.updated_at = datetime.now(UTC)
            session.flush()
            result = user.to_dict()
        if not bool(is_active):
            self.auth.invalidate_user_sessions(
                result["id"], actor=actor, role=actor_role
            )
        self._record(
            "security.user_status_changed", actor=actor, role=actor_role,
            target_type="user", target_id=result["username"], outcome="updated",
            evidence_ref=f"user:{result['id']}", previous_active=previous,
            new_active=bool(is_active),
        )
        return result

    def reset_password(self, user_id, new_password, *, actor="local-user",
                       actor_role="administrator"):
        self._require_admin(actor, actor_role)
        from app.models.security import SecurityUser

        new_password = _validate_password(new_password)
        salt = secrets.token_hex(16)
        now = datetime.now(UTC)
        with session_scope(self.db_path) as session:
            user = session.get(SecurityUser, int(user_id))
            if user is None:
                raise ValueError("user not found")
            user.password_hash = _hash_password(new_password, salt, DEFAULT_ITERATIONS)
            user.password_salt = salt
            user.password_iterations = 0
            user.password_changed_at = now
            user.updated_at = now
            user.failed_attempts = 0
            user.locked_until = None
            session.flush()
            result = user.to_dict()
        invalidated = self.auth.invalidate_user_sessions(
            result["id"], actor=actor, role=actor_role
        )
        self._record(
            "security.user_password_reset", actor=actor, role=actor_role,
            target_type="user", target_id=result["username"], outcome="updated",
            evidence_ref=f"user:{result['id']}", sessions_invalidated=invalidated,
        )
        return {**result, "sessions_invalidated": invalidated}


__all__ = ["UserAdminService"]
