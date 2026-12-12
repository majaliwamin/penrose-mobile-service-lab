"""Add remote email registrations.

Revision ID: 009_email_registrations
Revises: 008_device_history

The table stores expressions of interest captured from remote clients. It is
separate from ``security_users`` and holds no password or session material.
The migration is additive and idempotent on both SQLite and PostgreSQL.
"""
import sqlalchemy as sa

from alembic import op

revision = "009_email_registrations"
down_revision = "008_device_history"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "email_registrations" in inspector.get_table_names():
        return
    op.create_table(
        "email_registrations",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("email", sa.String(254), nullable=False),
        sa.Column("email_domain", sa.String(255), nullable=False, server_default=""),
        sa.Column("status", sa.String(24), nullable=False, server_default="pending"),
        sa.Column("source", sa.String(40), nullable=False, server_default="remote"),
        sa.Column("consent", sa.Boolean(), nullable=False, server_default=sa.false()),
        sa.Column("client_hash", sa.String(64), nullable=False, server_default=""),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("verified_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("notes_redacted", sa.Text(), nullable=True),
    )
    op.create_index(
        "ix_email_registrations_email", "email_registrations", ["email"], unique=True
    )
    op.create_index(
        "ix_email_registrations_email_domain", "email_registrations", ["email_domain"]
    )
    op.create_index("ix_email_registrations_status", "email_registrations", ["status"])
    op.create_index(
        "ix_email_registrations_created_at", "email_registrations", ["created_at"]
    )
    op.create_index(
        "ix_email_registrations_status_created",
        "email_registrations",
        ["status", "created_at"],
    )


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if "email_registrations" in inspector.get_table_names():
        op.drop_table("email_registrations")
