"""Align the migrated schema with the SQLAlchemy models.

Revision ID: 011_schema_alignment
Revises: 010_verified_identity_emails
Create Date: 2026-12-14

Earlier migrations drifted from ``app/models``: two timestamps stayed nullable,
``security_users.username`` was never enforced unique, and several indexes
differed from the model declarations. ``alembic check`` reported every one of
them, so autogenerate could not be used safely.

This migration backfills and tightens the two timestamps, enforces the username
uniqueness the security service already assumes, and adds the indexes the
models declare. It refuses to run while duplicate usernames exist: silently
picking a winner would lock the other accounts out.
"""

import sqlalchemy as sa

from alembic import op

revision = "011_schema_alignment"
down_revision = "010_verified_identity_emails"
branch_labels = None
depends_on = None


def _inspector():
    return sa.inspect(op.get_bind())


def _has_index(table, name):
    return any(index["name"] == name for index in _inspector().get_indexes(table))


def _duplicate_usernames():
    rows = op.get_bind().execute(
        sa.text(
            "SELECT username, COUNT(*) FROM security_users "
            "GROUP BY username HAVING COUNT(*) > 1 ORDER BY username"
        )
    ).fetchall()
    return [(row[0], int(row[1])) for row in rows]


def _backfill(table, column):
    op.get_bind().execute(
        sa.text(
            f"UPDATE {table} SET {column} = CURRENT_TIMESTAMP WHERE {column} IS NULL"
        )
    )


def upgrade():
    duplicates = _duplicate_usernames()
    if duplicates:
        listing = ", ".join(f"{name!r} ({count} rows)" for name, count in duplicates[:10])
        raise RuntimeError(
            "refusing to enforce unique security_users.username while duplicate "
            f"accounts exist: {listing}. Rename or remove them, then run the "
            "migration again."
        )

    _backfill("audit_events", "timestamp")
    _backfill("firmware_packages", "imported_at")

    with op.batch_alter_table("audit_events") as batch:
        batch.alter_column(
            "timestamp", existing_type=sa.DateTime(timezone=True), nullable=False
        )
    with op.batch_alter_table("firmware_packages") as batch:
        batch.alter_column(
            "imported_at", existing_type=sa.DateTime(timezone=True), nullable=False
        )

    if _has_index("security_users", "ix_security_users_username"):
        op.drop_index("ix_security_users_username", table_name="security_users")
    op.create_index(
        "ix_security_users_username", "security_users", ["username"], unique=True
    )

    if not _has_index("security_users", "ix_security_users_is_active"):
        op.create_index("ix_security_users_is_active", "security_users", ["is_active"])
    if not _has_index("repair_records", "ix_repair_records_created_at"):
        op.create_index("ix_repair_records_created_at", "repair_records", ["created_at"])


def downgrade():
    if _has_index("repair_records", "ix_repair_records_created_at"):
        op.drop_index("ix_repair_records_created_at", table_name="repair_records")
    if _has_index("security_users", "ix_security_users_is_active"):
        op.drop_index("ix_security_users_is_active", table_name="security_users")
    if _has_index("security_users", "ix_security_users_username"):
        op.drop_index("ix_security_users_username", table_name="security_users")
    op.create_index(
        "ix_security_users_username", "security_users", ["username"], unique=False
    )

    with op.batch_alter_table("firmware_packages") as batch:
        batch.alter_column(
            "imported_at", existing_type=sa.DateTime(timezone=True), nullable=True
        )
    with op.batch_alter_table("audit_events") as batch:
        batch.alter_column(
            "timestamp", existing_type=sa.DateTime(timezone=True), nullable=True
        )
