"""Add persistent diagnostic instrument registry and measurement history.

Revision ID: 009_phase23_instruments
Revises: 008_device_history
"""

import sqlalchemy as sa

from alembic import op

revision = "009_phase23_instruments"
down_revision = "008_device_history"
branch_labels = None
depends_on = None


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    if not _has_table("diagnostic_instruments"):
        op.create_table(
            "diagnostic_instruments",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("instrument_id", sa.String(180), nullable=False),
            sa.Column("kind", sa.String(60), nullable=False),
            sa.Column("manufacturer", sa.String(120), nullable=False),
            sa.Column("model", sa.String(160), nullable=False),
            sa.Column("serial_masked", sa.String(120), nullable=True),
            sa.Column("status", sa.String(30), nullable=False, server_default="registered"),
            sa.Column("protocol_status", sa.String(30), nullable=False, server_default="unsupported"),
            sa.Column("calibration_status", sa.String(30), nullable=False, server_default="unknown"),
            sa.Column("calibration_due_at", sa.String(80), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_diagnostic_instruments_instrument_id", "diagnostic_instruments", ["instrument_id"], unique=True)
        op.create_index("ix_diagnostic_instruments_kind", "diagnostic_instruments", ["kind"])
        op.create_index("ix_diagnostic_instruments_status", "diagnostic_instruments", ["status"])
    if not _has_table("instrument_measurements"):
        op.create_table(
            "instrument_measurements",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("instrument_record_id", sa.Integer(), sa.ForeignKey("diagnostic_instruments.id"), nullable=False),
            sa.Column("diagnostic_session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=True),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=True),
            sa.Column("evidence_id", sa.String(120), nullable=False),
            sa.Column("metric", sa.String(60), nullable=False),
            sa.Column("value", sa.String(80), nullable=False),
            sa.Column("unit", sa.String(20), nullable=False),
            sa.Column("source_type", sa.String(30), nullable=False),
            sa.Column("protocol_status", sa.String(30), nullable=False),
            sa.Column("observed_at", sa.String(80), nullable=False),
            sa.Column("actor", sa.String(120), nullable=False),
            sa.Column("evidence_json", sa.Text(), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        for name, table, columns, unique in [
            ("ix_instrument_measurements_instrument_record_id", "instrument_measurements", ["instrument_record_id"], False),
            ("ix_instrument_measurements_diagnostic_session_id", "instrument_measurements", ["diagnostic_session_id"], False),
            ("ix_instrument_measurements_repair_record_id", "instrument_measurements", ["repair_record_id"], False),
            ("ix_instrument_measurements_evidence_id", "instrument_measurements", ["evidence_id"], True),
            ("ix_instrument_measurements_metric", "instrument_measurements", ["metric"], False),
            ("ix_instrument_measurements_observed_at", "instrument_measurements", ["observed_at"], False),
            ("ix_instrument_measurements_created_at", "instrument_measurements", ["created_at"], False),
            ("ix_instrument_measurements_instrument_created", "instrument_measurements", ["instrument_record_id", "created_at"], False),
            ("ix_instrument_measurements_repair_created", "instrument_measurements", ["repair_record_id", "created_at"], False),
            ("ix_instrument_measurements_session_created", "instrument_measurements", ["diagnostic_session_id", "created_at"], False),
        ]:
            op.create_index(name, table, columns, unique=unique)


def downgrade():
    bind = op.get_bind()
    inspector = sa.inspect(bind)
    if inspector.has_table("instrument_measurements"):
        op.drop_table("instrument_measurements")
    if inspector.has_table("diagnostic_instruments"):
        op.drop_table("diagnostic_instruments")
