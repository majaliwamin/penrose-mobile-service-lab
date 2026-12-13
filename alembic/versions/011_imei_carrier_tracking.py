"""Add owner-bound IMEI registry and carrier request workflow.

Revision ID: 011_imei_carrier_tracking
Revises: 010_verified_identity_emails
"""
import sqlalchemy as sa

from alembic import op

revision = "011_imei_carrier_tracking"
down_revision = "010_verified_identity_emails"
branch_labels = None
depends_on = None


def upgrade():
    tables = set(sa.inspect(op.get_bind()).get_table_names())
    if "tracked_devices" not in tables:
        op.create_table(
            "tracked_devices",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("security_users.id"), nullable=False),
            sa.Column("imei_digest", sa.String(64), nullable=False),
            sa.Column("imei_last4", sa.String(4), nullable=False),
            sa.Column("sim_slot", sa.Integer(), nullable=False, server_default="1"),
            sa.Column("manufacturer", sa.String(80), nullable=False, server_default=""),
            sa.Column("model", sa.String(100), nullable=False, server_default=""),
            sa.Column("carrier", sa.String(40), nullable=False, server_default="unknown"),
            sa.Column("status", sa.String(24), nullable=False, server_default="active"),
            sa.Column("consent_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("last_checkin_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_tracked_devices_owner_user_id", "tracked_devices", ["owner_user_id"])
        op.create_index("ix_tracked_devices_imei_digest", "tracked_devices", ["imei_digest"], unique=True)
        op.create_index("ix_tracked_devices_status", "tracked_devices", ["status"])
        op.create_index("ix_tracked_devices_owner_status", "tracked_devices", ["owner_user_id", "status"])
    if "carrier_trace_requests" not in tables:
        op.create_table(
            "carrier_trace_requests",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("device_id", sa.Integer(), sa.ForeignKey("tracked_devices.id"), nullable=False),
            sa.Column("owner_user_id", sa.Integer(), sa.ForeignKey("security_users.id"), nullable=False),
            sa.Column("carrier", sa.String(40), nullable=False),
            sa.Column("reason", sa.String(40), nullable=False, server_default="lost_device"),
            sa.Column("status", sa.String(32), nullable=False, server_default="prepared"),
            sa.Column("operator_reference", sa.String(120), nullable=False, server_default=""),
            sa.Column("response_summary", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        )
        op.create_index("ix_carrier_trace_requests_device_id", "carrier_trace_requests", ["device_id"])
        op.create_index("ix_carrier_trace_requests_owner_user_id", "carrier_trace_requests", ["owner_user_id"])
        op.create_index("ix_carrier_trace_owner_status", "carrier_trace_requests", ["owner_user_id", "status"])


def downgrade():
    op.drop_table("carrier_trace_requests")
    op.drop_table("tracked_devices")
