"""Add persistent, redacted device observation history.

Revision ID: 008_device_history
Revises: 007_hardening
"""
import sqlalchemy as sa

from alembic import op

revision = "008_device_history"
down_revision = "007_hardening"
branch_labels = None
depends_on = None


def upgrade():
    inspector = sa.inspect(op.get_bind())
    if "device_observation_events" in inspector.get_table_names():
        return
    op.create_table(
        "device_observation_events",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("session_id", sa.String(36), nullable=False),
        sa.Column("observed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("event", sa.String(40), nullable=False),
        sa.Column("device_id", sa.String(64), nullable=False, server_default=""),
        sa.Column("transport", sa.String(40), nullable=False, server_default=""),
        sa.Column("endpoint_masked", sa.String(160), nullable=False, server_default=""),
        sa.Column("connection_state", sa.String(40), nullable=False, server_default=""),
        sa.Column("freshness", sa.String(20), nullable=False, server_default=""),
        sa.Column("detail_redacted", sa.Text(), nullable=False, server_default=""),
    )
    op.create_index("ix_device_observation_events_session_id", "device_observation_events", ["session_id"])
    op.create_index("ix_device_observation_events_observed_at", "device_observation_events", ["observed_at"])
    op.create_index("ix_device_observation_events_event", "device_observation_events", ["event"])
    op.create_index("ix_device_observation_events_device_id", "device_observation_events", ["device_id"])
    op.create_index("ix_device_observation_time_event", "device_observation_events", ["observed_at", "event"])


def downgrade():
    inspector = sa.inspect(op.get_bind())
    if "device_observation_events" in inspector.get_table_names():
        op.drop_table("device_observation_events")
