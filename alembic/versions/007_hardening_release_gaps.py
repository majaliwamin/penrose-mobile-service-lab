"""Add release-gap hardening tables and hardware result reason.

Revision ID: 007_hardening
Revises: 006_phase14
Create Date: 2026-11-27

This additive migration preserves all Phase 1–14 tables and rows. It adds a
reason column to Phase 14 validation items and creates only missing local
maintenance/retention tables. It never deletes records.
"""

import sqlalchemy as sa

from alembic import op

revision = "007_hardening"
down_revision = "006_phase14"
branch_labels = None
depends_on = None


MAINTENANCE_TABLES = ("maintenance_jobs", "maintenance_runs")

COLUMN_INDEXES = {
    "maintenance_jobs": (
        ("ix_maintenance_jobs_name", ["name"], True),
        ("ix_maintenance_jobs_enabled", ["enabled"], False),
        ("ix_maintenance_jobs_scope", ["scope"], False),
        ("ix_maintenance_jobs_next_run_at", ["next_run_at"], False),
    ),
    "maintenance_runs": (
        ("ix_maintenance_runs_job_id", ["job_id"], False),
        ("ix_maintenance_runs_status", ["status"], False),
        ("ix_maintenance_runs_mode", ["mode"], False),
        ("ix_maintenance_runs_started_at", ["started_at"], False),
        ("ix_maintenance_runs_job_status", ["job_id", "status"], False),
    ),
}


def _inspector():
    return sa.inspect(op.get_bind())


def _has_table(name):
    return name in _inspector().get_table_names()


def _has_column(table, name):
    return any(column["name"] == name for column in _inspector().get_columns(table))


def _has_index(table, name):
    return any(index["name"] == name for index in _inspector().get_indexes(table))


def _columns():
    ts = lambda: sa.DateTime(timezone=True)
    return {
        "maintenance_jobs": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("job_type", sa.String(60), nullable=False, server_default="retention"),
            sa.Column("scope", sa.String(80), nullable=False),
            sa.Column("retention_days", sa.Integer(), nullable=False, server_default="30"),
            sa.Column("interval_hours", sa.Integer(), nullable=False, server_default="24"),
            sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("dry_run_default", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("created_by", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
            sa.Column("last_run_at", ts(), nullable=True),
            sa.Column("next_run_at", ts(), nullable=True),
        ],
        "maintenance_runs": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("job_id", sa.Integer(), sa.ForeignKey("maintenance_jobs.id"), nullable=False, index=False),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("role", sa.String(40), nullable=False, server_default="system"),
            sa.Column("mode", sa.String(20), nullable=False, server_default="dry_run"),
            sa.Column("status", sa.String(20), nullable=False, server_default="success"),
            sa.Column("scanned", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("deleted", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("skipped", sa.Integer(), nullable=False, server_default="0"),
            sa.Column("preview_json", sa.Text(), nullable=False, server_default="[]"),
            sa.Column("details_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("error_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("started_at", ts(), nullable=False),
            sa.Column("finished_at", ts(), nullable=True),
        ],
    }


def upgrade():
    definitions = _columns()
    if _has_table("validation_items") and not _has_column("validation_items", "reason_redacted"):
        op.add_column(
            "validation_items",
            sa.Column("reason_redacted", sa.Text(), nullable=False, server_default=""),
        )
    for table in MAINTENANCE_TABLES:
        if not _has_table(table):
            op.create_table(table, *definitions[table])
    for table, indexes in COLUMN_INDEXES.items():
        if not _has_table(table):
            continue
        for name, columns, unique in indexes:
            if not _has_index(table, name):
                op.create_index(name, table, columns, unique=unique)


def downgrade():
    for table, indexes in COLUMN_INDEXES.items():
        if not _has_table(table):
            continue
        for name, _columns, _unique in indexes:
            if _has_index(table, name):
                op.drop_index(name, table_name=table)
    for table in reversed(MAINTENANCE_TABLES):
        if _has_table(table):
            op.drop_table(table)
    if _has_table("validation_items") and _has_column("validation_items", "reason_redacted"):
        op.drop_column("validation_items", "reason_redacted")
