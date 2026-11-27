"""Add Phase 8 diagnostic sessions, findings and report tables.

Revision ID: 002_phase8
Revises: 001_phase7
Create Date: 2026-11-27
"""

import sqlalchemy as sa

from alembic import op

revision = "002_phase8"
down_revision = "001_phase7"
branch_labels = None
depends_on = None


TABLES = (
    "repair_records",
    "diagnostic_sessions",
    "diagnostic_results",
    "diagnostic_findings",
    "technician_observations",
    "report_artifacts",
    "diagnostic_settings",
)


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    """Create only missing tables so existing Phase 6/7 records are preserved."""
    if not _has_table("repair_records"):
        op.create_table(
            "repair_records",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("reference", sa.String(120), nullable=False, unique=True),
            sa.Column("device_identifier", sa.String(255), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="open"),
            sa.Column("notes", sa.Text(), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        )
        op.create_index("ix_repair_records_reference", "repair_records", ["reference"], unique=True)
        op.create_index("ix_repair_records_status", "repair_records", ["status"])

    if not _has_table("diagnostic_sessions"):
        op.create_table(
            "diagnostic_sessions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("device_serial_masked", sa.String(255), nullable=False, server_default=""),
            sa.Column("connection_mode", sa.String(40), nullable=False, server_default="unknown"),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="completed"),
            sa.Column("cancellation_reason", sa.Text(), nullable=True),
            sa.Column("modules_json", sa.Text(), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
        )
        op.create_index("ix_diagnostic_sessions_created_at", "diagnostic_sessions", ["created_at"])
        op.create_index("ix_diagnostic_sessions_status", "diagnostic_sessions", ["status"])
        op.create_index("ix_diagnostic_sessions_repair_record_id", "diagnostic_sessions", ["repair_record_id"])
        op.create_index("ix_diag_session_device", "diagnostic_sessions", ["device_serial_masked", "created_at"])

    if not _has_table("diagnostic_results"):
        op.create_table(
            "diagnostic_results",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("module", sa.String(80), nullable=False),
            sa.Column("test_key", sa.String(120), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("status", sa.String(40), nullable=False),
            sa.Column("severity", sa.String(40), nullable=False, server_default="info"),
            sa.Column("evidence_json", sa.Text(), nullable=True),
            sa.Column("details_json", sa.Text(), nullable=True),
        )
        for column in ("session_id", "module", "test_key", "status"):
            op.create_index(f"ix_diagnostic_results_{column}", "diagnostic_results", [column])

    if not _has_table("diagnostic_findings"):
        op.create_table(
            "diagnostic_findings",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("finding_id", sa.String(120), nullable=False),
            sa.Column("title", sa.String(255), nullable=False),
            sa.Column("category", sa.String(80), nullable=False),
            sa.Column("severity", sa.String(40), nullable=False),
            sa.Column("payload_json", sa.Text(), nullable=True),
        )
        for column in ("session_id", "finding_id", "category", "severity"):
            op.create_index(f"ix_diagnostic_findings_{column}", "diagnostic_findings", [column])
        op.create_index("ix_diag_finding_session", "diagnostic_findings", ["session_id", "finding_id"])

    if not _has_table("technician_observations"):
        op.create_table(
            "technician_observations",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("author", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("kind", sa.String(40), nullable=False, server_default="observation"),
            sa.Column("text_redacted", sa.Text(), nullable=False),
            sa.Column("metadata_json", sa.Text(), nullable=True),
        )
        for column in ("session_id", "created_at", "kind"):
            op.create_index(f"ix_technician_observations_{column}", "technician_observations", [column])

    if not _has_table("report_artifacts"):
        op.create_table(
            "report_artifacts",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("format", sa.String(10), nullable=False),
            sa.Column("path", sa.Text(), nullable=False),
            sa.Column("checksum_sha256", sa.String(64), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
        )
        for column in ("session_id", "repair_record_id", "created_at", "format"):
            op.create_index(f"ix_report_artifacts_{column}", "report_artifacts", [column])

    if not _has_table("diagnostic_settings"):
        op.create_table(
            "diagnostic_settings",
            sa.Column("key", sa.String(120), primary_key=True),
            sa.Column("value_json", sa.Text(), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )


def downgrade():
    """Remove only Phase 8 tables; Phase 6/7 records are untouched."""
    for name in reversed(TABLES):
        if _has_table(name):
            op.drop_table(name)
