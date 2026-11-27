"""Add Phase 14 pilot validation and release-candidate tables.

Revision ID: 006_phase14
Revises: 005_phase11
Create Date: 2026-11-27

This additive migration preserves all Phase 7–11 tables and rows. It creates
only missing tables/indexes and its downgrade removes only Phase 14 objects.
"""

import sqlalchemy as sa

from alembic import op

revision = "006_phase14"
down_revision = "005_phase11"
branch_labels = None
depends_on = None


TABLES = (
    "validation_plans",
    "validation_runs",
    "validation_items",
    "validation_evidence",
    "pilot_feedback_items",
    "feedback_dispositions",
    "release_blockers",
    "release_gate_results",
    "release_manifests",
    "known_limitations",
)

COLUMN_INDEXES = {
    "validation_plans": (
        ("ix_validation_plans_status", ["status"], False),
        ("ix_validation_plans_created_by", ["created_by"], False),
        ("ix_validation_plans_created_at", ["created_at"], False),
    ),
    "validation_runs": (
        ("ix_validation_runs_plan_id", ["plan_id"], False),
        ("ix_validation_runs_status", ["status"], False),
        ("ix_validation_runs_actor", ["actor"], False),
        ("ix_validation_runs_started_at", ["started_at"], False),
        ("ix_validation_runs_plan_status", ["plan_id", "status"], False),
    ),
    "validation_items": (
        ("ix_validation_items_run_id", ["run_id"], False),
        ("ix_validation_items_plan_id", ["plan_id"], False),
        ("ix_validation_items_category", ["category"], False),
        ("ix_validation_items_status", ["status"], False),
        ("ix_validation_items_case_type", ["case_type"], False),
        ("ix_validation_items_case_id", ["case_id"], False),
        ("ix_validation_items_run_status", ["run_id", "status"], False),
        ("ix_validation_items_case", ["case_type", "case_id"], False),
    ),
    "validation_evidence": (
        ("ix_validation_evidence_run_id", ["run_id"], False),
        ("ix_validation_evidence_item_id", ["item_id"], False),
        ("ix_validation_evidence_sha256", ["sha256"], False),
        ("ix_validation_evidence_created_at", ["created_at"], False),
        ("ix_validation_evidence_run_item", ["run_id", "item_id"], False),
    ),
    "pilot_feedback_items": (
        ("ix_pilot_feedback_items_source_type", ["source_type"], False),
        ("ix_pilot_feedback_items_source_id", ["source_id"], False),
        ("ix_pilot_feedback_items_rating", ["rating"], False),
        ("ix_pilot_feedback_items_severity", ["severity"], False),
        ("ix_pilot_feedback_items_status", ["status"], False),
        ("ix_pilot_feedback_items_case_id", ["case_id"], False),
        ("ix_pilot_feedback_items_created_at", ["created_at"], False),
    ),
    "feedback_dispositions": (
        ("ix_feedback_dispositions_feedback_id", ["feedback_id"], False),
        ("ix_feedback_dispositions_validation_item_id", ["validation_item_id"], False),
        ("ix_feedback_dispositions_blocker_id", ["blocker_id"], False),
        ("ix_feedback_dispositions_disposition", ["disposition"], False),
        ("ix_feedback_dispositions_created_at", ["created_at"], False),
        ("ix_feedback_dispositions_feedback_disposition", ["feedback_id", "disposition"], False),
    ),
    "release_blockers": (
        ("ix_release_blockers_source_type", ["source_type"], False),
        ("ix_release_blockers_source_id", ["source_id"], False),
        ("ix_release_blockers_severity", ["severity"], False),
        ("ix_release_blockers_status", ["status"], False),
        ("ix_release_blockers_created_at", ["created_at"], False),
        ("ix_release_blockers_status_severity", ["status", "severity"], False),
    ),
    "release_gate_results": (
        ("ix_release_gate_results_manifest_id", ["manifest_id"], False),
        ("ix_release_gate_results_name", ["name"], False),
        ("ix_release_gate_results_status", ["status"], False),
        ("ix_release_gate_results_checked_at", ["checked_at"], False),
        ("ix_release_gates_manifest_status", ["manifest_id", "status"], False),
    ),
    "release_manifests": (
        ("ix_release_manifests_label", ["label"], False),
        ("ix_release_manifests_app_version", ["app_version"], False),
        ("ix_release_manifests_status", ["status"], False),
        ("ix_release_manifests_generated_at", ["generated_at"], False),
        ("ix_release_manifests_checksum_sha256", ["checksum_sha256"], False),
    ),
    "known_limitations": (
        ("ix_known_limitations_version", ["version"], False),
        ("ix_known_limitations_status", ["status"], False),
        ("ix_known_limitations_created_at", ["created_at"], False),
        ("ix_known_limitations_version_status", ["version", "status"], False),
    ),
}


def _has_table(name):
    return name in sa.inspect(op.get_bind()).get_table_names()


def _has_index(table, name):
    return any(index["name"] == name for index in sa.inspect(op.get_bind()).get_indexes(table))


def _columns():
    ts = lambda: sa.DateTime(timezone=True)
    ref = lambda length=240: sa.String(length)
    return {
        "validation_plans": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("title", sa.String(160), nullable=False),
            sa.Column("scope", sa.String(80), nullable=False),
            sa.Column("release_candidate", sa.String(80), nullable=False),
            sa.Column("template", sa.String(80), nullable=False, server_default="generic"),
            sa.Column("description_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("created_by", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
        "validation_runs": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("validation_plans.id"), nullable=False),
            sa.Column("status", sa.String(30), nullable=False, server_default="draft"),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("started_at", ts(), nullable=False),
            sa.Column("signed_off_at", ts(), nullable=True),
            sa.Column("summary_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("unresolved_risks_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("environment_json", sa.Text(), nullable=True),
            sa.Column("evidence_ref", ref(), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
        "validation_items": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("validation_runs.id"), nullable=False),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("validation_plans.id"), nullable=False),
            sa.Column("title", sa.String(200), nullable=False),
            sa.Column("category", sa.String(80), nullable=False, server_default="general"),
            sa.Column("status", sa.String(30), nullable=False, server_default="not_run"),
            sa.Column("evidence_ref", ref(), nullable=False, server_default=""),
            sa.Column("observed_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("notes_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("limitations_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("environment_json", sa.Text(), nullable=True),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("case_type", sa.String(60), nullable=False, server_default=""),
            sa.Column("case_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("regression_ref", ref(), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
        "validation_evidence": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("run_id", sa.Integer(), sa.ForeignKey("validation_runs.id"), nullable=False),
            sa.Column("item_id", sa.Integer(), sa.ForeignKey("validation_items.id"), nullable=True),
            sa.Column("artifact_type", sa.String(60), nullable=False, server_default="reference"),
            sa.Column("reference_redacted", ref(), nullable=False),
            sa.Column("sha256", sa.String(64), nullable=False, server_default=""),
            sa.Column("source", sa.String(120), nullable=False, server_default="technician"),
            sa.Column("captured_by", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("preview_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
        ],
        "pilot_feedback_items": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("source_type", sa.String(60), nullable=False, server_default="pilot"),
            sa.Column("source_id", sa.String(160), nullable=False, server_default=""),
            sa.Column("rating", sa.String(40), nullable=False, server_default="not_helpful"),
            sa.Column("severity", sa.String(30), nullable=False, server_default="medium"),
            sa.Column("note_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("role", sa.String(40), nullable=False, server_default="technician"),
            sa.Column("status", sa.String(30), nullable=False, server_default="open"),
            sa.Column("case_id", sa.String(120), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
        ],
        "feedback_dispositions": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("feedback_id", sa.Integer(), sa.ForeignKey("pilot_feedback_items.id"), nullable=False),
            sa.Column("feedback_type", sa.String(60), nullable=False, server_default="pilot_feedback"),
            sa.Column("validation_item_id", sa.Integer(), sa.ForeignKey("validation_items.id"), nullable=True),
            sa.Column("blocker_id", sa.Integer(), sa.ForeignKey("release_blockers.id"), nullable=True),
            sa.Column("disposition", sa.String(40), nullable=False),
            sa.Column("rationale_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("role", sa.String(40), nullable=False, server_default="technician"),
            sa.Column("regression_ref", ref(), nullable=False, server_default=""),
            sa.Column("audit_event_id", sa.Integer(), nullable=True),
            sa.Column("created_at", ts(), nullable=False),
        ],
        "release_blockers": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("source_type", sa.String(60), nullable=False, server_default="validation"),
            sa.Column("source_id", sa.String(160), nullable=False, server_default=""),
            sa.Column("title_redacted", sa.String(200), nullable=False),
            sa.Column("severity", sa.String(30), nullable=False, server_default="medium"),
            sa.Column("status", sa.String(30), nullable=False, server_default="open"),
            sa.Column("rationale_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("role", sa.String(40), nullable=False, server_default="technician"),
            sa.Column("scope", sa.String(160), nullable=False, server_default=""),
            sa.Column("waiver_actor", sa.String(120), nullable=False, server_default=""),
            sa.Column("waiver_at", ts(), nullable=True),
            sa.Column("waiver_justification_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("waiver_scope", sa.String(160), nullable=False, server_default=""),
            sa.Column("regression_ref", ref(), nullable=False, server_default=""),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
        "release_gate_results": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("manifest_id", sa.Integer(), sa.ForeignKey("release_manifests.id"), nullable=True),
            sa.Column("name", sa.String(120), nullable=False),
            sa.Column("status", sa.String(30), nullable=False),
            sa.Column("detail_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("evidence_ref", ref(), nullable=False, server_default=""),
            sa.Column("checked_at", ts(), nullable=False),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
        ],
        "release_manifests": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("label", sa.String(120), nullable=False),
            sa.Column("app_version", sa.String(40), nullable=False),
            sa.Column("schema_version", sa.String(80), nullable=False, server_default="unknown"),
            sa.Column("git_commit", sa.String(80), nullable=False, server_default=""),
            sa.Column("status", sa.String(30), nullable=False, server_default="generated"),
            sa.Column("generated_at", ts(), nullable=False),
            sa.Column("generated_by", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("document_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("checksum_sha256", sa.String(64), nullable=False, server_default=""),
            sa.Column("gate_summary_json", sa.Text(), nullable=False, server_default="{}"),
            sa.Column("blocker_count", sa.Integer(), nullable=False, server_default="0"),
        ],
        "known_limitations": [
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("version", sa.String(40), nullable=False),
            sa.Column("title_redacted", sa.String(200), nullable=False),
            sa.Column("detail_redacted", sa.Text(), nullable=False, server_default=""),
            sa.Column("evidence_ref", ref(), nullable=False, server_default=""),
            sa.Column("status", sa.String(30), nullable=False, server_default="open"),
            sa.Column("actor", sa.String(120), nullable=False, server_default="local-user"),
            sa.Column("created_at", ts(), nullable=False),
            sa.Column("updated_at", ts(), nullable=False),
        ],
    }


def upgrade():
    definitions = _columns()
    for table in TABLES:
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
        for name, _index_columns, _unique in indexes:
            if _has_index(table, name):
                op.drop_index(name, table_name=table)
    for table in reversed(TABLES):
        if _has_table(table):
            op.drop_table(table)
