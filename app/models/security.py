"""Phase 11 security, administration and backup persistence models.

These tables are additive. Password hashes, salts and session token hashes are
stored only as digests; raw passwords and raw tokens are never persisted. Audit
context is redacted before storage. No Phase 7–10 row is modified by Phase 11.
"""

import json
from datetime import UTC, datetime

from sqlalchemy import Boolean, DateTime, ForeignKey, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from app.core.database import Base


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _now():
    return datetime.now(UTC)


def _iso(value):
    return value.isoformat() if value else None


class SecurityUser(Base):
    __tablename__ = "security_users"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    username: Mapped[str] = mapped_column(String(80), unique=True, index=True)
    display_name_redacted: Mapped[str] = mapped_column(String(120), default="")
    role: Mapped[str] = mapped_column(String(40), default="technician", index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, index=True)
    password_hash: Mapped[str] = mapped_column(String(128))
    password_salt: Mapped[str] = mapped_column(String(64))
    password_iterations: Mapped[int] = mapped_column(Integer, default=210_000)
    failed_attempts: Mapped[int] = mapped_column(Integer, default=0)
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    password_changed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "username": self.username,
            "display_name": self.display_name_redacted,
            "role": self.role,
            "is_active": bool(self.is_active),
            "failed_attempts": int(self.failed_attempts or 0),
            "locked_until": _iso(self.locked_until),
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
            "last_login_at": _iso(self.last_login_at),
            "password_changed_at": _iso(self.password_changed_at),
        }


class AuthSession(Base):
    __tablename__ = "auth_sessions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    token_hash: Mapped[str] = mapped_column(String(64), unique=True, index=True)
    user_id: Mapped[int] = mapped_column(ForeignKey("security_users.id"), index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    invalidated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "user_id": self.user_id,
            "created_at": _iso(self.created_at),
            "expires_at": _iso(self.expires_at),
            "last_seen_at": _iso(self.last_seen_at),
            "invalidated_at": _iso(self.invalidated_at),
            "active": self.invalidated_at is None and self.expires_at > datetime.now(UTC),
        }


class RolePermission(Base):
    __tablename__ = "role_permissions"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    role: Mapped[str] = mapped_column(String(40), index=True)
    permission: Mapped[str] = mapped_column(String(80), index=True)
    description: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)

    def to_dict(self):
        return {
            "id": self.id,
            "role": self.role,
            "permission": self.permission,
            "description": self.description,
        }


class SecurityAuditEvent(Base):
    __tablename__ = "security_audit_events"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    timestamp: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user")
    role: Mapped[str] = mapped_column(String(40), default="system")
    action: Mapped[str] = mapped_column(String(120), index=True)
    target_type: Mapped[str] = mapped_column(String(80), default="")
    target_id: Mapped[str] = mapped_column(String(120), default="")
    outcome: Mapped[str] = mapped_column(String(40), default="recorded", index=True)
    evidence_ref: Mapped[str] = mapped_column(String(240), default="")
    details_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    prev_hash: Mapped[str] = mapped_column(String(64))
    digest: Mapped[str] = mapped_column(String(64), index=True)

    def to_dict(self):
        return {
            "id": self.id,
            "timestamp": _iso(self.timestamp),
            "actor": self.actor,
            "role": self.role,
            "action": self.action,
            "target_type": self.target_type,
            "target_id": self.target_id,
            "outcome": self.outcome,
            "evidence_ref": self.evidence_ref,
            "details": _loads(self.details_json) or {},
            "prev_hash": self.prev_hash,
            "digest": self.digest,
        }


class AppSetting(Base):
    __tablename__ = "app_settings"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    key: Mapped[str] = mapped_column(String(120), unique=True, index=True)
    value_json: Mapped[str] = mapped_column(Text, default="null")
    description: Mapped[str] = mapped_column(Text, default="")
    is_secret_ref: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_by: Mapped[str] = mapped_column(String(120), default="local-user")
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, onupdate=_now)

    def to_dict(self, *, reveal_secrets=False):
        value = _loads(self.value_json)
        if self.is_secret_ref and not reveal_secrets:
            value = "[MASKED]"
        return {
            "id": self.id,
            "key": self.key,
            "value": value,
            "description": self.description,
            "is_secret_ref": bool(self.is_secret_ref),
            "updated_by": self.updated_by,
            "created_at": _iso(self.created_at),
            "updated_at": _iso(self.updated_at),
        }


class BackupRecord(Base):
    __tablename__ = "backup_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=_now, index=True)
    actor: Mapped[str] = mapped_column(String(120), default="local-user")
    label_redacted: Mapped[str] = mapped_column(String(160), default="")
    package_path: Mapped[str] = mapped_column(Text)
    manifest_json: Mapped[str] = mapped_column(Text)
    checksum_sha256: Mapped[str] = mapped_column(String(64), index=True)
    app_version: Mapped[str] = mapped_column(String(40), default="")
    db_version: Mapped[str] = mapped_column(String(80), default="")
    status: Mapped[str] = mapped_column(String(40), default="created", index=True)
    notes_redacted: Mapped[str | None] = mapped_column(Text, nullable=True)

    def to_dict(self):
        return {
            "id": self.id,
            "created_at": _iso(self.created_at),
            "actor": self.actor,
            "label": self.label_redacted,
            "package_path": self.package_path,
            "manifest": _loads(self.manifest_json) or {},
            "checksum_sha256": self.checksum_sha256,
            "app_version": self.app_version,
            "db_version": self.db_version,
            "status": self.status,
            "notes": self.notes_redacted,
        }


Index("ix_security_users_active_role", SecurityUser.is_active, SecurityUser.role)
Index("ix_auth_sessions_user_active", AuthSession.user_id, AuthSession.invalidated_at)
Index("ix_role_permissions_role_permission", RolePermission.role, RolePermission.permission, unique=True)
Index("ix_security_audit_action_outcome", SecurityAuditEvent.action, SecurityAuditEvent.outcome)
Index("ix_backup_records_created_status", BackupRecord.created_at, BackupRecord.status)
