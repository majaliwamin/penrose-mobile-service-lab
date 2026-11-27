"""Add Phase 11 security, administration and backup tables.

Revision ID: 005_phase11
Revises: 004_phase10
Create Date: 2026-11-27

This additive migration preserves all Phase 7–10 tables and rows. It creates
only missing tables/indexes and its downgrade removes only Phase 11 tables.
"""

import sqlalchemy as sa

from alembic import op

revision = "005_phase11"
down_revision = "004_phase10"
branch_labels = None
depends_on = None


TABLES = (
    "security_users",
    "auth_sessions",
    "role_permissions",
    "security_audit_events",
    "app_settings",
    "backup_records",
)

INDEXES = {
    "security_users": (
        ("ix_security_users_username", ["username"], False),
        ("ix_security_users_role", ["role"], False),
        ("ix_security_users_created_at", ["created_at"], False),
        ("ix_security_users_active_role", ["is_active", "role"], False),
    ),
    "auth_sessions": (
        ("ix_auth_sessions_token_hash", ["token_hash"], True),
        ("ix_auth_sessions_user_id", ["user_id"], False),
        ("ix_auth_sessions_created_at", ["created_at"], False),
        ("ix_auth_sessions_expires_at", ["expires_at"], False),
        ("ix_auth_sessions_user_active", ["user_id", "invalidated_at"], False),
    ),
    "role_permissions": (
        ("ix_role_permissions_role", ["role"], False),
        ("ix_role_permissions_permission", ["permission"], False),
        ("ix_role_permissions_role_permission", ["role", "permission"], True),
    ),
    "security_audit_events": (
        ("ix_security_audit_events_timestamp", ["timestamp"], False),
        ("ix_security_audit_events_action", ["action"], False),
        ("ix_security_audit_events_outcome", ["outcome"], False),
        ("ix_security_audit_events_digest", ["digest"], False),
        ("ix_security_audit_action_outcome", ["action", "outcome"], False),
    ),
    "app_settings": (
        ("ix_app_settings_key", ["key"], True),
    ),
    "backup_records": (
        ("ix_backup_records_created_at", ["created_at"], False),
        ("ix_backup_records_checksum_sha256", ["checksum_sha256"], False),
        ("ix_backup_records_status", ["status"], False),
        ("ix_backup_records_created_status", ["created_at", "status"], False),
    ),
}


def _has_table(name):
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_index(table, name):
    return any(index["name"] == name for index in sa.inspect(op.get_bind()).get_indexes(table))


def _cols():
    ts = lambda: sa.DateTime(timezone=True)
    return {
        "security_users": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("username", sa.String(80), nullable=False),
            sa.Column("display_name_redacted", sa.String(120), nullable=False, server_default=""),
            sa.Column("role", sa.String(40), nullable=False, server_default="technician"),
            sa.Column("is_active", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("password_hash", sa.String(128), nullable=False),
            sa.Column("password_salt", sa.String(64), nullable=False),
            sa.Column("password_iterations", sa.Integer(), nullable=False, server_default="210000"),
            sa.Column("failed_attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("locked_until", ts(), nullable=True),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
            sa.Column("last_login_at", ts(), nullable=True),
            sa.Column("password_changed_at", ts(), nullable=True),
        ],
        "auth_sessions": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("token_hash", sa.String(64), nullable=False),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("security_users.id"), nullable=False),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("expires_at", ts(), nullable=False),
            sa.Column("last_seen_at", ts(), nullable=True),
            sa.Column("invalidated_at", ts(), nullable=True),
        ],
        "role_permissions": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("role", sa.String(40), nullable=False),
            sa.Column("permission", sa.String(80), nullable=False),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
        ],
        "security_audit_events": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("timestamp", ts(), nullable=False),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("role", sa.String(40), nullable=False, server_default="system"),
            sa.Column("action", sa.String(120), nullable=False),
            sa.Column("target_type", sa.String(80), nullable=False, server_default=""),
            sa.Column("target_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("outcome", sa.String(40), nullable=False, server_default="recorded"),
            sa.Column("evidence_ref", sa.String(240), nullable=False, server_default=""),
            sa.Column("details_json", sa.Text(), nullable=True),
            sa.Column("prev_hash", sa.String(64), nullable=False),
            sa.Column("digest", sa.String(64), nullable=False),
        ],
        "app_settings": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("key", sa.String(120), nullable=False),
            sa.Column("value_json", sa.Text(), nullable=False, server_default="null"),
            sa.Column("description", sa.Text(), nullable=False, server_default=""),
            sa.Column("is_secret_ref", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("updated_by", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
        "backup_records": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("label_redacted", sa.String(160), nullable=False, server_default=""),
            sa.Column("package_path", sa.Text(), nullable=False),
            sa.Column("manifest_json", sa.Text(), nullable=False),
            sa.Column("checksum_sha256", sa.String(64), nullable=False),
            sa.Column("app_version", sa.String(40), nullable=False, server_default=""),
            sa.Column("db_version", sa.String(80), nullable=False, server_default=""),
            sa.Column("status", sa.String(40), nullable=False, server_default="created"),
            sa.Column("notes_redacted", sa.Text(), nullable=True),
        ],
    }


def upgrade():
    """Create only missing Phase 11 tables and indexes."""
    columns = _cols()
    for table in TABLES:
        if not _has_table(table):
            op.create_table(table, *columns[table])

    for table, indexes in INDEXES.items():
        if not _has_table(table):
            continue
        for name, fields, unique in indexes:
            if not _has_index(table, name):
                op.create_index(name, table, fields, unique=unique)


def downgrade():
    """Remove only Phase 11 tables, in reverse dependency order."""
    for table, indexes in reversed(list(INDEXES.items())):
        if not _has_table(table):
            continue
        for name, _fields, _unique in reversed(indexes):
            if _has_index(table, name):
                op.drop_index(name, table_name=table)
    for table in reversed(TABLES):
        if _has_table(table):
            op.drop_table(table)
