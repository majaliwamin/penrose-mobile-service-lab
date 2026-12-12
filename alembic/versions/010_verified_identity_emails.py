"""Add verified identity email bindings and verification challenges.

Revision ID: 010_verified_identity_emails
Revises: 009_email_registrations
"""
import sqlalchemy as sa

from alembic import op

revision = "010_verified_identity_emails"
down_revision = "009_email_registrations"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    tables = set(inspector.get_table_names())
    if "identity_emails" not in tables:
        op.create_table(
            "identity_emails",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("user_id", sa.Integer(), sa.ForeignKey("security_users.id"), nullable=False, unique=True),
            sa.Column("email", sa.String(254), nullable=False, unique=True),
            sa.Column("verified_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_identity_emails_user_id", "identity_emails", ["user_id"], unique=True)
        op.create_index("ix_identity_emails_email", "identity_emails", ["email"], unique=True)
    if "email_verification_challenges" not in tables:
        op.create_table(
            "email_verification_challenges",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("email", sa.String(254), nullable=False),
            sa.Column("username", sa.String(80), nullable=False),
            sa.Column("display_name", sa.String(120), nullable=False, server_default=""),
            sa.Column("password_hash", sa.String(128), nullable=False),
            sa.Column("password_salt", sa.String(64), nullable=False),
            sa.Column("password_iterations", sa.Integer(), nullable=False, server_default="210000"),
            sa.Column("code_salt", sa.String(64), nullable=False),
            sa.Column("code_hash", sa.String(64), nullable=False),
            sa.Column("code_key_version", sa.String(16), nullable=False, server_default="v1"),
            sa.Column("attempts", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        )
        op.create_index("ix_email_verification_challenges_email", "email_verification_challenges", ["email"])
        op.create_index("ix_email_verification_challenges_created_at", "email_verification_challenges", ["created_at"])
        op.create_index("ix_email_verification_challenges_expires_at", "email_verification_challenges", ["expires_at"])
        op.create_index("ix_email_challenges_email_created", "email_verification_challenges", ["email", "created_at"])


def downgrade():
    op.drop_table("email_verification_challenges")
    op.drop_table("identity_emails")
