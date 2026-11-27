"""Guided, read-only firmware import workflow."""

from pathlib import Path

from app.core.audit import AuditService
from app.models.firmware import ArchiveStatus, SourceClassification
from app.services.firmware.compatibility import CompatibilityEngine
from app.services.firmware.detector import FirmwareFormatDetector
from app.services.firmware.integrity import FirmwareIntegrityEngine
from app.services.firmware.metadata import FirmwareMetadataExtractor
from app.services.firmware.repository import FirmwareRepository
from app.services.firmware.schemas import ImportReport

INCOMPLETE_SUFFIXES = (".part", ".crdownload", ".download", ".tmp")


class FirmwareImporter:
    def __init__(self, db_path=None, repository=None):
        self.repository = repository or FirmwareRepository(db_path)
        self.db_path = db_path
        self.detector = FirmwareFormatDetector()
        self.integrity = FirmwareIntegrityEngine()
        self.metadata = FirmwareMetadataExtractor()
        self.compatibility = CompatibilityEngine()
        self.audit = AuditService(self.db_path)

    def import_file(
        self, path, source_url=None,
        source_classification=SourceClassification.UNKNOWN,
        expected_sha256=None, notes=None, save=True,
    ):
        path = Path(path)
        report = ImportReport(
            source_path=str(path),
            source_classification=(
                source_classification
                if isinstance(source_classification, SourceClassification)
                else SourceClassification(str(source_classification).lower())
            ),
        )

        if not path.is_file():
            report.add_step("select firmware file", "FAILED", "File does not exist or is not a regular file.")
            report.summary = "Import aborted: firmware file not found."
            return report
        report.add_step("select firmware file", "OK", f"{path.name} ({path.stat().st_size} bytes)")

        identification = self.detector.detect(path)
        report.format = identification.format
        report.add_step(
            "detect package format", "OK",
            f"{identification.format.value} (confidence: {identification.confidence}; {'; '.join(identification.reasons)})",
        )

        integrity = self.integrity.inspect(path, identification, expected_sha256=expected_sha256)
        report.integrity = integrity
        report.add_step(
            "calculate SHA-256", "OK",
            f"{integrity.sha256} ({integrity.file_size} bytes). Hash is not proof of authenticity.",
        )

        meta = self.metadata.extract(path, identification, integrity)
        report.metadata = meta
        report.add_step(
            "extract available metadata", "OK",
            "Extracted: " + (", ".join(
                f"{key}={value}" for key, value in {
                    "manufacturer": meta.manufacturer, "model": meta.exact_model,
                    "codename": meta.codename, "android": meta.android_version,
                    "build": meta.build_number,
                }.items() if value
            ) or "none available"),
        )
        candidates = ", ".join(
            f"{key}: {', '.join(values)}" for key, values in meta.candidates.items() if values
        ) or "none"
        report.add_step("identify manufacturer/model candidates", "OK", candidates)

        if path.name.lower().endswith(INCOMPLETE_SUFFIXES):
            integrity.archive_status = ArchiveStatus.INCOMPLETE
            integrity.add_check("filename", False, "filename indicates an incomplete download")
        status_detail = f"archive status: {integrity.archive_status.value}; checks: " + "; ".join(
            f"{check.name}={'ok' if check.ok else 'failed'}" for check in integrity.checks
        ) or "no checks available"
        report.add_step("validate archive integrity", "OK" if integrity.safe_to_open else "WARNING", status_detail)

        duplicate = self.repository.find_by_hash(integrity.sha256)
        report.duplicate_of = duplicate["id"] if duplicate else None
        report.add_step(
            "check for duplicates", "OK",
            f"duplicate of repository record #{duplicate['id']}" if duplicate else "no duplicate hash found",
        )

        report.add_step(
            "record source and trust classification", "OK",
            f"source={source_url or 'not supplied'}; classification={report.source_classification.value}. "
            "Classification is user-declared, not verified.",
        )

        if save:
            combined_notes = notes or ""
            if duplicate:
                suffix = f"Duplicate of record #{duplicate['id']}."
                combined_notes = (combined_notes + " " + suffix).strip()
            package = self.repository.add(
                path, meta, identification, integrity,
                source_url=source_url,
                source_classification=report.source_classification,
                notes=combined_notes or None,
            )
            report.repository_id = package["id"]
            report.add_step("save package metadata", "OK", f"repository record #{package['id']}")
            self.audit.record(
                "firmware.import", "firmware_package", package["id"],
                sha256=integrity.sha256, path=str(path),
                format=identification.format.value,
                archive_status=integrity.archive_status.value,
                source_classification=report.source_classification.value,
                duplicate_of=report.duplicate_of,
            )
        else:
            report.add_step("save package metadata", "SKIPPED", "save=False requested")
            self.audit.record(
                "firmware.dry_run", "firmware_package", None,
                sha256=integrity.sha256, path=str(path),
                format=identification.format.value,
            )

        report.summary = (
            f"Imported {identification.format.value} package {path.name}. "
            f"SHA-256 calculated: {integrity.sha256}. "
            f"Archive status: {integrity.archive_status.value}. "
            + (f"Duplicate of #{report.duplicate_of}. " if report.duplicate_of else "")
            + "Authenticity and cryptographic signatures were not verified."
        )
        report.add_step("generate import report", "OK", report.summary)
        return report
