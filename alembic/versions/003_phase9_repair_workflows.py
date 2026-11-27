"""Add Phase 9 controlled repair workflow tables.

Revision ID: 003_phase9
Revises: 002_phase8
Create Date: 2026-11-27

This additive migration preserves all Phase 7/8 tables and rows.
"""

import sqlalchemy as sa

from alembic import op

revision = "003_phase9"
down_revision = "002_phase8"
branch_labels = None
depends_on = None


TABLES = (
    "repair_plans",
    "repair_preflights",
    "repair_confirmations",
    "repair_step_executions",
    "repair_rollbacks",
    "repair_verifications",
    "repair_reports",
)

INDEXES = {
    "repair_plans": (
        ("ix_repair_plans_repair_record_id", ["repair_record_id"]),
        ("ix_repair_plans_diagnostic_session_id", ["diagnostic_session_id"]),
        ("ix_repair_plans_created_at", ["created_at"]),
        ("ix_repair_plans_status", ["status"]),
        ("ix_repair_plans_device_serial_digest", ["device_serial_digest"]),
        ("ix_repair_plans_firmware_package_id", ["firmware_package_id"]),
        ("ix_repair_plan_record_status", ["repair_record_id", "status"]),
    ),
    "repair_preflights": (
        ("ix_repair_preflights_plan_id", ["plan_id"]),
        ("ix_repair_preflights_created_at", ["created_at"]),
        ("ix_repair_preflights_status", ["status"]),
        ("ix_repair_preflight_plan_created", ["plan_id", "created_at"]),
    ),
    "repair_confirmations": (
        ("ix_repair_confirmations_plan_id", ["plan_id"]),
        ("ix_repair_confirmations_preflight_id", ["preflight_id"]),
        ("ix_repair_confirmations_created_at", ["created_at"]),
        ("ix_repair_confirmations_status", ["status"]),
        ("ix_repair_confirmations_digest", ["digest"]),
        ("ix_repair_confirmation_plan_status", ["plan_id", "status"]),
    ),
    "repair_step_executions": (
        ("ix_repair_step_executions_plan_id", ["plan_id"]),
        ("ix_repair_step_executions_confirmation_id", ["confirmation_id"]),
        ("ix_repair_step_executions_operation_id", ["operation_id"]),
        ("ix_repair_step_executions_status", ["status"]),
        ("ix_repair_step_plan_sequence", ["plan_id", "sequence"]),
    ),
    "repair_rollbacks": (
        ("ix_repair_rollbacks_step_id", ["step_id"]),
        ("ix_repair_rollbacks_plan_id", ["plan_id"]),
        ("ix_repair_rollbacks_created_at", ["created_at"]),
        ("ix_repair_rollbacks_status", ["status"]),
        ("ix_repair_rollback_plan_created", ["plan_id", "created_at"]),
    ),
    "repair_verifications": (
        ("ix_repair_verifications_plan_id", ["plan_id"]),
        ("ix_repair_verifications_repair_record_id", ["repair_record_id"]),
        ("ix_repair_verifications_before_session_id", ["before_session_id"]),
        ("ix_repair_verifications_after_session_id", ["after_session_id"]),
        ("ix_repair_verifications_created_at", ["created_at"]),
        ("ix_repair_verifications_verdict", ["verdict"]),
        ("ix_repair_verification_plan_created", ["plan_id", "created_at"]),
    ),
    "repair_reports": (
        ("ix_repair_reports_plan_id", ["plan_id"]),
        ("ix_repair_reports_repair_record_id", ["repair_record_id"]),
        ("ix_repair_reports_created_at", ["created_at"]),
        ("ix_repair_reports_format", ["format"]),
        ("ix_repair_report_plan_created", ["plan_id", "created_at"]),
    ),
}


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table, name):
    return name in {item["name"] for item in sa.inspect(op.get_bind()).get_indexes(table)}


def _create_indexes(table):
    for name, columns in INDEXES.get(table, ()):  # pragma: no branch - data table
        op.create_index(name, table, columns)


def upgrade():
    """Create only missing Phase 9 tables; never rewrite existing records."""
    if not _has_table("repair_plans"):
        op.create_table(
            "repair_plans",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("diagnostic_session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("status", sa.String(40), nullable=False, server_default="planned"),
            sa.Column("device_serial_masked", sa.String(255), nullable=False),
            sa.Column("device_serial_digest", sa.String(64), nullable=False),
            sa.Column("firmware_package_id", sa.Integer(), sa.ForeignKey("firmware_packages.id"), nullable=True),
            sa.Column("actions_json", sa.Text(), nullable=False),
            sa.Column("warnings_json", sa.Text(), nullable=True),
            sa.Column("notes_redacted", sa.Text(), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
        )
        _create_indexes("repair_plans")

    if not _has_table("repair_preflights"):
        op.create_table(
            "repair_preflights",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("status", sa.String(40), nullable=False, server_default="blocked"),
            sa.Column("checks_json", sa.Text(), nullable=False),
            sa.Column("identity_json", sa.Text(), nullable=True),
            sa.Column("compatibility_json", sa.Text(), nullable=True),
            sa.Column("blockers_json", sa.Text(), nullable=True),
            sa.Column("warnings_json", sa.Text(), nullable=True),
            sa.Column("firmware_snapshot_json", sa.Text(), nullable=True),
            sa.Column("digest", sa.String(64), nullable=False),
        )
        _create_indexes("repair_preflights")

    if not _has_table("repair_confirmations"):
        op.create_table(
            "repair_confirmations",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("preflight_id", sa.Integer(), sa.ForeignKey("repair_preflights.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("status", sa.String(40), nullable=False, server_default="active"),
            sa.Column("text_redacted", sa.String(255), nullable=False),
            sa.Column("warnings_acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("assertions_json", sa.Text(), nullable=False),
            sa.Column("digest", sa.String(64), nullable=False),
            sa.Column("notes_redacted", sa.Text(), nullable=True),
        )
        _create_indexes("repair_confirmations")

    if not _has_table("repair_step_executions"):
        op.create_table(
            "repair_step_executions",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("confirmation_id", sa.Integer(), sa.ForeignKey("repair_confirmations.id"), nullable=False),
            sa.Column("operation_id", sa.String(80), nullable=False),
            sa.Column("sequence", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(40), nullable=False, server_default="pending"),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("started_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("command_json", sa.Text(), nullable=True),
            sa.Column("command_digest", sa.String(64), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
            sa.Column("error_redacted", sa.Text(), nullable=True),
            sa.Column("rollback_attempted", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        _create_indexes("repair_step_executions")

    if not _has_table("repair_rollbacks"):
        op.create_table(
            "repair_rollbacks",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("step_id", sa.Integer(), sa.ForeignKey("repair_step_executions.id"), nullable=False),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("operation_id", sa.String(80), nullable=False),
            sa.Column("status", sa.String(40), nullable=False, server_default="attempted"),
            sa.Column("reason_redacted", sa.Text(), nullable=True),
            sa.Column("command_json", sa.Text(), nullable=True),
            sa.Column("command_digest", sa.String(64), nullable=True),
            sa.Column("result_json", sa.Text(), nullable=True),
        )
        _create_indexes("repair_rollbacks")

    if not _has_table("repair_verifications"):
        op.create_table(
            "repair_verifications",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("before_session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("after_session_id", sa.Integer(), sa.ForeignKey("diagnostic_sessions.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("verdict", sa.String(40), nullable=False, server_default="inconclusive"),
            sa.Column("summary_json", sa.Text(), nullable=False),
            sa.Column("comparison_json", sa.Text(), nullable=True),
            sa.Column("evidence_json", sa.Text(), nullable=True),
            sa.Column("limitations_json", sa.Text(), nullable=True),
        )
        _create_indexes("repair_verifications")

    if not _has_table("repair_reports"):
        op.create_table(
            "repair_reports",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("format", sa.String(10), nullable=False),
            sa.Column("path", sa.Text(), nullable=False),
            sa.Column("checksum_sha256", sa.String(64), nullable=True),
            sa.Column("metadata_json", sa.Text(), nullable=True),
        )
        _create_indexes("repair_reports")


def downgrade():
    """Remove only Phase 9 tables; Phase 7/8 records are untouched."""
    for table in reversed(TABLES):
        if _has_table(table):
            for name, _columns in reversed(INDEXES.get(table, ())):  # pragma: no branch
                if _has_index(table, name):
                    op.drop_index(name, table_name=table)
            op.drop_table(table)
