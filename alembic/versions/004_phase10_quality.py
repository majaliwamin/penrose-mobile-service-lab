"""Add Phase 10 QA, case-intelligence and compliance tables.

Revision ID: 004_phase10
Revises: 003_phase9
Create Date: 2026-11-27

This additive migration preserves all Phase 7/8/9 tables and rows.
"""

import sqlalchemy as sa

from alembic import op

revision = "004_phase10"
down_revision = "003_phase9"
branch_labels = None
depends_on = None


TABLES = (
    "qa_reviews",
    "qa_checklist_items",
    "qa_signoffs",
    "qa_defects",
    "qa_overrides",
    "case_index",
    "case_feedback",
    "compliance_exports",
    "quality_audit_events",
)

INDEXES = {
    "qa_reviews": (
        ("ix_qa_reviews_repair_record_id", ["repair_record_id"]),
        ("ix_qa_reviews_plan_id", ["plan_id"]),
        ("ix_qa_reviews_verification_id", ["verification_id"]),
        ("ix_qa_reviews_created_at", ["created_at"]),
        ("ix_qa_reviews_status", ["status"]),
        ("ix_qa_review_record_status", ["repair_record_id", "status"]),
    ),
    "qa_checklist_items": (
        ("ix_qa_checklist_items_review_id", ["review_id"]),
        ("ix_qa_checklist_items_key", ["key"]),
        ("ix_qa_checklist_items_status", ["status"]),
        ("ix_qa_checklist_items_category", ["category"]),
        ("ix_qa_item_review_status", ["review_id", "status"]),
    ),
    "qa_signoffs": (
        ("ix_qa_signoffs_review_id", ["review_id"]),
        ("ix_qa_signoffs_repair_record_id", ["repair_record_id"]),
        ("ix_qa_signoffs_created_at", ["created_at"]),
        ("ix_qa_signoffs_decision", ["decision"]),
    ),
    "qa_defects": (
        ("ix_qa_defects_review_id", ["review_id"]),
        ("ix_qa_defects_repair_record_id", ["repair_record_id"]),
        ("ix_qa_defects_created_at", ["created_at"]),
        ("ix_qa_defects_severity", ["severity"]),
        ("ix_qa_defects_status", ["status"]),
    ),
    "qa_overrides": (
        ("ix_qa_overrides_review_id", ["review_id"]),
        ("ix_qa_overrides_repair_record_id", ["repair_record_id"]),
        ("ix_qa_overrides_created_at", ["created_at"]),
    ),
    "case_index": (
        ("ix_case_index_repair_record_id", ["repair_record_id"]),
        ("ix_case_index_plan_id", ["plan_id"]),
        ("ix_case_index_created_at", ["created_at"]),
        ("ix_case_index_reference", ["reference"]),
        ("ix_case_index_manufacturer", ["manufacturer"]),
        ("ix_case_index_model", ["model"]),
        ("ix_case_index_codename", ["codename"]),
        ("ix_case_index_category", ["category"]),
        ("ix_case_index_verification_outcome", ["verification_outcome"]),
        ("ix_case_index_qa_outcome", ["qa_outcome"]),
        ("ix_case_index_device", ["manufacturer", "model", "codename"]),
        ("ix_case_index_outcomes", ["verification_outcome", "qa_outcome"]),
    ),
    "case_feedback": (
        ("ix_case_feedback_case_id", ["case_id"]),
        ("ix_case_feedback_source_case_id", ["source_case_id"]),
        ("ix_case_feedback_created_at", ["created_at"]),
        ("ix_case_feedback_rating", ["rating"]),
    ),
    "compliance_exports": (
        ("ix_compliance_exports_created_at", ["created_at"]),
        ("ix_compliance_exports_scope_type", ["scope_type"]),
        ("ix_compliance_exports_scope_value", ["scope_value"]),
        ("ix_compliance_exports_status", ["status"]),
    ),
    "quality_audit_events": (
        ("ix_quality_audit_events_timestamp", ["timestamp"]),
        ("ix_quality_audit_events_actor", ["actor"]),
        ("ix_quality_audit_events_repair_record_id", ["repair_record_id"]),
        ("ix_quality_audit_events_action", ["action"]),
        ("ix_quality_audit_events_outcome", ["outcome"]),
        ("ix_quality_audit_events_digest", ["digest"]),
        ("ix_quality_audit_record_action", ["repair_record_id", "action"]),
    ),
}


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def _has_index(table, name):
    return name in {item["name"] for item in sa.inspect(op.get_bind()).get_indexes(table)}


def _create_indexes(table):
    for name, columns in INDEXES.get(table, ()):  # pragma: no branch - data table
        if not _has_index(table, name):
            op.create_index(name, table, columns)


def upgrade():
    """Create only missing Phase 10 tables; never rewrite existing records."""
    if not _has_table("qa_reviews"):
        op.create_table(
            "qa_reviews",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=True),
            sa.Column("verification_id", sa.Integer(), sa.ForeignKey("repair_verifications.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("completed_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("status", sa.String(40), nullable=False, server_default="pending_qa"),
            sa.Column("checklist_template", sa.String(80), nullable=False, server_default="general"),
            sa.Column("evidence_json", sa.Text(), nullable=True),
            sa.Column("reason_redacted", sa.Text(), nullable=True),
            sa.Column("manual_selection", sa.Boolean(), nullable=False, server_default=sa.false()),
        )
        _create_indexes("qa_reviews")

    if not _has_table("qa_checklist_items"):
        op.create_table(
            "qa_checklist_items",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("review_id", sa.Integer(), sa.ForeignKey("qa_reviews.id"), nullable=False),
            sa.Column("key", sa.String(80), nullable=False),
            sa.Column("prompt", sa.Text(), nullable=False),
            sa.Column("category", sa.String(80), nullable=False, server_default="general"),
            sa.Column("status", sa.String(20), nullable=False, server_default="needs_review"),
            sa.Column("required", sa.Boolean(), nullable=False, server_default=sa.true()),
            sa.Column("evidence_ref", sa.String(255), nullable=True),
            sa.Column("notes_redacted", sa.Text(), nullable=True),
            sa.Column("actor", sa.String(80), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        )
        _create_indexes("qa_checklist_items")

    if not _has_table("qa_signoffs"):
        op.create_table(
            "qa_signoffs",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("review_id", sa.Integer(), sa.ForeignKey("qa_reviews.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("role", sa.String(40), nullable=False),
            sa.Column("decision", sa.String(40), nullable=False),
            sa.Column("justification_redacted", sa.Text(), nullable=True),
            sa.Column("evidence_ref", sa.String(255), nullable=True),
            sa.Column("digest", sa.String(64), nullable=False),
        )
        _create_indexes("qa_signoffs")

    if not _has_table("qa_defects"):
        op.create_table(
            "qa_defects",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("review_id", sa.Integer(), sa.ForeignKey("qa_reviews.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("severity", sa.String(20), nullable=False),
            sa.Column("reason_redacted", sa.Text(), nullable=False),
            sa.Column("corrective_action_redacted", sa.Text(), nullable=False),
            sa.Column("evidence_ref", sa.String(255), nullable=True),
            sa.Column("status", sa.String(40), nullable=False, server_default="open"),
            sa.Column("resolved_at", sa.DateTime(timezone=True), nullable=True),
        )
        _create_indexes("qa_defects")

    if not _has_table("qa_overrides"):
        op.create_table(
            "qa_overrides",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("review_id", sa.Integer(), sa.ForeignKey("qa_reviews.id"), nullable=False),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("role", sa.String(40), nullable=False),
            sa.Column("previous_status", sa.String(40), nullable=False),
            sa.Column("new_status", sa.String(40), nullable=False),
            sa.Column("justification_redacted", sa.Text(), nullable=False),
            sa.Column("evidence_ref", sa.String(255), nullable=True),
        )
        _create_indexes("qa_overrides")

    if not _has_table("case_index"):
        op.create_table(
            "case_index",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("repair_record_id", sa.Integer(), sa.ForeignKey("repair_records.id"), nullable=False),
            sa.Column("plan_id", sa.Integer(), sa.ForeignKey("repair_plans.id"), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False, server_default="local-technician"),
            sa.Column("reference", sa.String(120), nullable=False),
            sa.Column("manufacturer", sa.String(80), nullable=True),
            sa.Column("model", sa.String(80), nullable=True),
            sa.Column("codename", sa.String(80), nullable=True),
            sa.Column("category", sa.String(80), nullable=False, server_default="unspecified"),
            sa.Column("symptom_tokens_json", sa.Text(), nullable=True),
            sa.Column("finding_tokens_json", sa.Text(), nullable=True),
            sa.Column("action_tokens_json", sa.Text(), nullable=True),
            sa.Column("firmware_metadata_json", sa.Text(), nullable=True),
            sa.Column("source_refs_json", sa.Text(), nullable=True),
            sa.Column("verification_outcome", sa.String(40), nullable=False, server_default="not_run"),
            sa.Column("qa_outcome", sa.String(40), nullable=False, server_default="not_reviewed"),
            sa.Column("notes_redacted", sa.Text(), nullable=True),
            sa.Column("preview_redacted", sa.Text(), nullable=True),
            sa.Column("digest", sa.String(64), nullable=False),
            sa.UniqueConstraint("repair_record_id", name="uq_case_index_repair_record"),
        )
        _create_indexes("case_index")

    if not _has_table("case_feedback"):
        op.create_table(
            "case_feedback",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("case_id", sa.Integer(), sa.ForeignKey("case_index.id"), nullable=False),
            sa.Column("source_case_id", sa.Integer(), sa.ForeignKey("case_index.id"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("rating", sa.String(20), nullable=False),
            sa.Column("note_redacted", sa.Text(), nullable=True),
        )
        _create_indexes("case_feedback")

    if not _has_table("compliance_exports"):
        op.create_table(
            "compliance_exports",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("role", sa.String(40), nullable=False),
            sa.Column("scope_type", sa.String(20), nullable=False),
            sa.Column("scope_value", sa.String(255), nullable=False),
            sa.Column("formats_json", sa.Text(), nullable=False),
            sa.Column("filters_json", sa.Text(), nullable=True),
            sa.Column("record_counts_json", sa.Text(), nullable=True),
            sa.Column("redaction_acknowledged", sa.Boolean(), nullable=False, server_default=sa.false()),
            sa.Column("manifest_json", sa.Text(), nullable=True),
            sa.Column("checksum_sha256", sa.String(64), nullable=True),
            sa.Column("status", sa.String(20), nullable=False, server_default="completed"),
            sa.Column("error_redacted", sa.Text(), nullable=True),
        )
        _create_indexes("compliance_exports")


    if not _has_table("quality_audit_events"):
        op.create_table(
            "quality_audit_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("timestamp", sa.DateTime(timezone=True), nullable=False),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("role", sa.String(40), nullable=False, server_default="unknown"),
            sa.Column("repair_record_id", sa.Integer(), nullable=True),
            sa.Column("action", sa.String(120), nullable=False),
            sa.Column("evidence_ref", sa.String(255), nullable=True),
            sa.Column("outcome", sa.String(40), nullable=False, server_default="recorded"),
            sa.Column("details_json", sa.Text(), nullable=True),
            sa.Column("prev_hash", sa.String(64), nullable=False),
            sa.Column("digest", sa.String(64), nullable=False),
        )
        _create_indexes("quality_audit_events")


def downgrade():
    """Remove only Phase 10 tables; Phase 7/8/9 records are untouched."""
    for table in reversed(TABLES):
        if _has_table(table):
            for name, _columns in reversed(INDEXES.get(table, ())):  # pragma: no branch
                if _has_index(table, name):
                    op.drop_index(name, table_name=table)
            op.drop_table(table)
