"""Facade used by the PySide6 firmware workspace."""

import json

from app.core.audit import AuditService
from app.models.firmware import ArchiveStatus, SignatureStatus
from app.services.firmware.compatibility import CompatibilityEngine
from app.services.firmware.importer import FirmwareImporter
from app.services.firmware.repository import FirmwareRepository
from app.services.firmware.schemas import DeviceContext


class FirmwareWorkspaceService:
    def __init__(self, db_path=None):
        self.db_path = db_path
        self.repository = FirmwareRepository(db_path)
        self.importer = FirmwareImporter(db_path, self.repository)
        self.compatibility = CompatibilityEngine()
        self.audit = AuditService(db_path)

    def overview(self):
        return self.repository.overview()

    def search(self, **filters):
        return self.repository.list(**filters)

    def inspect(self, package_id):
        row = self.repository.get(package_id)
        if not row:
            return None
        return {
            **row,
            "metadata": self._load(row.get("metadata_json"), default={}),
            "integrity": self._load(row.get("integrity_json"), default={}),
            "contents": self._load(row.get("contents_json"), default=[]),
            "partitions": self._load(row.get("partitions_json"), default=[]),
            "verification": {
                "hash_calculated": bool(row.get("sha256")),
                "hash_matched_reference": self._load(row.get("integrity_json"), {}).get("hash_matched_reference"),
                "signature_status": row.get("signature_status", SignatureStatus.UNAVAILABLE.value),
                "archive_status": row.get("archive_status", ArchiveStatus.NOT_CHECKED.value),
                "authenticity_claim": "None. A calculated SHA-256 does not establish authenticity.",
            },
            "compatibility": self._load(row.get("compatibility_explanation"), default=None),
        }

    def compare(self, device_report, package_id):
        row = self.repository.get(package_id)
        if not row:
            return None
        context = (
            device_report
            if isinstance(device_report, DeviceContext)
            else DeviceContext.from_report(device_report)
        )
        integrity = self.inspect(package_id)["integrity"]
        assessment = self.compatibility.compare(context, row, integrity)
        self.repository.set_compatibility(package_id, assessment)
        self.audit.record(
            "firmware.compatibility_check", "firmware_package", package_id,
            result=assessment.status.value,
            device_serial=context.serial,
        )
        return assessment

    def import_file(self, *args, **kwargs):
        return self.importer.import_file(*args, **kwargs)

    @staticmethod
    def _load(value, default):
        if not value:
            return default
        try:
            return json.loads(value)
        except (TypeError, ValueError):
            return default
