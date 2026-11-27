"""Add Phase 7 firmware repository and audit tables.

Revision ID: 001_phase7
Revises:
Create Date: 2026-11-27
"""

import sqlalchemy as sa

from alembic import op

revision = "001_phase7"
down_revision = None
branch_labels = None
depends_on = None


def _has_table(name):
    return sa.inspect(op.get_bind()).has_table(name)


def upgrade():
    if not _has_table("firmware_packages"):
        op.create_table(
            "firmware_packages",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("manufacturer", sa.String(80)),
            sa.Column("exact_model", sa.String(120)),
            sa.Column("codename", sa.String(120)),
            sa.Column("hardware_revision", sa.String(80)),
            sa.Column("chipset_manufacturer", sa.String(80)),
            sa.Column("chipset_model", sa.String(120)),
            sa.Column("android_version", sa.String(40)),
            sa.Column("build_number", sa.String(120)),
            sa.Column("build_fingerprint", sa.Text()),
            sa.Column("security_patch_level", sa.String(40)),
            sa.Column("region", sa.String(40)),
            sa.Column("release_date", sa.String(20)),
            sa.Column("package_format", sa.String(40), nullable=False),
            sa.Column("filename", sa.String(500), nullable=False),
            sa.Column("file_path", sa.Text(), nullable=False),
            sa.Column("file_size", sa.Integer(), nullable=False),
            sa.Column("sha256", sa.String(64)),
            sa.Column("imported_at", sa.DateTime(timezone=True)),
            sa.Column("source_url", sa.Text()),
            sa.Column("source_classification", sa.String(40), nullable=False),
            sa.Column("signature_status", sa.String(40), nullable=False),
            sa.Column("archive_status", sa.String(40), nullable=False),
            sa.Column("compatibility_assessment", sa.String(40)),
            sa.Column("compatibility_explanation", sa.Text()),
            sa.Column("notes", sa.Text()),
            sa.Column("contents_json", sa.Text()),
            sa.Column("partitions_json", sa.Text()),
            sa.Column("metadata_json", sa.Text()),
            sa.Column("integrity_json", sa.Text()),
        )
        for name, columns in (
            ("ix_firmware_packages_manufacturer", ["manufacturer"]),
            ("ix_firmware_packages_exact_model", ["exact_model"]),
            ("ix_firmware_packages_codename", ["codename"]),
            ("ix_firmware_packages_android_version", ["android_version"]),
            ("ix_firmware_packages_region", ["region"]),
            ("ix_firmware_packages_package_format", ["package_format"]),
            ("ix_firmware_packages_sha256", ["sha256"]),
            ("ix_firmware_packages_build_number", ["build_number"]),
            ("ix_firmware_packages_source_classification", ["source_classification"]),
            ("ix_firmware_packages_signature_status", ["signature_status"]),
            ("ix_firmware_packages_archive_status", ["archive_status"]),
            ("ix_firmware_packages_compatibility_assessment", ["compatibility_assessment"]),
            ("ix_firmware_packages_imported_at", ["imported_at"]),
            ("ix_firmware_hash_model", ["sha256", "exact_model"]),
            ("ix_firmware_manufacturer_model", ["manufacturer", "exact_model"]),
        ):
            op.create_index(name, "firmware_packages", columns)

    if not _has_table("audit_events"):
        op.create_table(
            "audit_events",
            sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
            sa.Column("timestamp", sa.DateTime(timezone=True)),
            sa.Column("action", sa.String(80), nullable=False),
            sa.Column("entity_type", sa.String(80), nullable=False),
            sa.Column("entity_id", sa.String(255)),
            sa.Column("actor", sa.String(80), nullable=False),
            sa.Column("details_json", sa.Text()),
        )
        for name, columns in (
            ("ix_audit_events_timestamp", ["timestamp"]),
            ("ix_audit_events_action", ["action"]),
            ("ix_audit_events_entity_type", ["entity_type"]),
        ):
            op.create_index(name, "audit_events", columns)


def downgrade():
    if _has_table("audit_events"):
        op.drop_table("audit_events")
    if _has_table("firmware_packages"):
        op.drop_table("firmware_packages")
