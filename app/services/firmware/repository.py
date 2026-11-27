"""Searchable local firmware repository backed by SQLAlchemy."""

import json
from collections import Counter
from pathlib import Path

from sqlalchemy import or_

from app.core.database import get_session, init_db
from app.models.firmware import (
    ArchiveStatus,
    FirmwareFormat,
    FirmwarePackage,
    SignatureStatus,
    SourceClassification,
)
from app.services.firmware.schemas import FirmwareMetadata, IntegrityResult


class FirmwareRepository:
    def __init__(self, db_path=None):
        self.db_path = db_path
        init_db(self.db_path)

    def add(
        self, source_path, metadata, identification, integrity,
        source_url=None, source_classification=SourceClassification.UNKNOWN,
        notes=None,
    ):
        path = Path(source_path)
        meta: FirmwareMetadata = metadata or FirmwareMetadata()
        result: IntegrityResult | None = integrity
        with get_session(self.db_path) as session:
            package = FirmwarePackage(
                manufacturer=meta.manufacturer,
                exact_model=meta.exact_model,
                codename=meta.codename,
                hardware_revision=meta.hardware_revision,
                chipset_manufacturer=meta.chipset_manufacturer,
                chipset_model=meta.chipset_model,
                android_version=meta.android_version,
                build_number=meta.build_number,
                build_fingerprint=meta.build_fingerprint,
                security_patch_level=meta.security_patch_level,
                region=meta.region,
                release_date=meta.release_date,
                package_format=identification.format.value if identification else FirmwareFormat.UNSUPPORTED.value,
                filename=path.name,
                file_path=str(path.resolve()),
                file_size=result.file_size if result else (path.stat().st_size if path.exists() else 0),
                sha256=result.sha256 if result else None,
                source_url=source_url,
                source_classification=(
                    source_classification.value
                    if isinstance(source_classification, SourceClassification)
                    else str(source_classification)
                ),
                signature_status=result.signature_status.value if result else SignatureStatus.UNAVAILABLE.value,
                archive_status=result.archive_status.value if result else ArchiveStatus.NOT_CHECKED.value,
                metadata_json=json.dumps(meta.to_dict(), ensure_ascii=False),
                integrity_json=json.dumps(result.to_dict(), ensure_ascii=False) if result else None,
                contents_json=json.dumps(result.contents, ensure_ascii=False) if result else None,
                partitions_json=json.dumps(result.partitions, ensure_ascii=False) if result else None,
                notes=notes,
            )
            session.add(package)
            session.commit()
            session.refresh(package)
            package_id = package.id
        return self.get(package_id)

    def get(self, package_id):
        with get_session(self.db_path) as session:
            package = session.get(FirmwarePackage, int(package_id))
            return package.to_dict() if package else None

    def find_by_hash(self, sha256, exclude_id=None):
        if not sha256:
            return None
        with get_session(self.db_path) as session:
            query = session.query(FirmwarePackage).filter(FirmwarePackage.sha256 == sha256.lower())
            if exclude_id is not None:
                query = query.filter(FirmwarePackage.id != int(exclude_id))
            package = query.order_by(FirmwarePackage.id).first()
            return package.to_dict() if package else None

    def list(
        self, search=None, manufacturer=None, android_version=None,
        region=None, package_format=None, sort_by="imported_at",
        descending=True, limit=None,
    ):
        with get_session(self.db_path) as session:
            query = session.query(FirmwarePackage)
            if search:
                term = f"%{search.strip().lower()}%"
                query = query.filter(or_(
                    FirmwarePackage.exact_model.ilike(term),
                    FirmwarePackage.codename.ilike(term),
                    FirmwarePackage.chipset_manufacturer.ilike(term),
                    FirmwarePackage.chipset_model.ilike(term),
                    FirmwarePackage.build_number.ilike(term),
                    FirmwarePackage.filename.ilike(term),
                ))
            if manufacturer:
                query = query.filter(FirmwarePackage.manufacturer == manufacturer)
            if android_version:
                query = query.filter(FirmwarePackage.android_version == android_version)
            if region:
                query = query.filter(FirmwarePackage.region == region.upper())
            if package_format:
                query = query.filter(FirmwarePackage.package_format == package_format.upper())

            allowed = {
                "imported_at": FirmwarePackage.imported_at,
                "file_size": FirmwarePackage.file_size,
                "model": FirmwarePackage.exact_model,
                "manufacturer": FirmwarePackage.manufacturer,
            }
            column = allowed.get(sort_by, FirmwarePackage.imported_at)
            query = query.order_by(column.desc() if descending else column.asc())
            if limit:
                query = query.limit(limit)
            return [package.to_dict() for package in query.all()]

    def set_compatibility(self, package_id, assessment):
        status = assessment.status.value if hasattr(assessment.status, "value") else str(assessment.status)
        explanation = json.dumps(assessment.to_dict(), ensure_ascii=False)
        with get_session(self.db_path) as session:
            package = session.get(FirmwarePackage, int(package_id))
            if not package:
                return None
            package.compatibility_assessment = status
            package.compatibility_explanation = explanation
            session.commit()
        return self.get(package_id)

    def delete(self, package_id):
        with get_session(self.db_path) as session:
            package = session.get(FirmwarePackage, int(package_id))
            if not package:
                return False
            session.delete(package)
            session.commit()
            return True

    def count(self):
        with get_session(self.db_path) as session:
            return session.query(FirmwarePackage).count()

    def overview(self):
        items = self.list()
        manufacturers = Counter(item["manufacturer"] or "Unknown" for item in items)
        formats = Counter(item["package_format"] for item in items)
        hashes = Counter(item["sha256"] for item in items if item["sha256"])
        verified = sum(
            1 for item in items if item["signature_status"] == SignatureStatus.VERIFIED.value
        )
        problems = sum(
            1 for item in items
            if item["archive_status"] in (ArchiveStatus.INVALID.value, ArchiveStatus.INCOMPLETE.value)
        )
        return {
            "total": len(items),
            "by_manufacturer": dict(manufacturers),
            "by_format": dict(formats),
            "verified": verified,
            "unverified": len(items) - verified,
            "corrupted_or_incomplete": problems,
            "duplicate_hashes": {key: count for key, count in hashes.items() if count > 1},
            "duplicate_packages": sum(count - 1 for count in hashes.values() if count > 1),
            "recent": items[:10],
            "assessments": dict(Counter(
                item["compatibility_assessment"] or "NOT_ASSESSED" for item in items
            )),
        }
