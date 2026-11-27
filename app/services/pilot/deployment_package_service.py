"""Phase 14 Windows release-candidate package and export generation."""

from pathlib import Path
from typing import ClassVar

from app.core.database import get_session
from app.models.pilot import ReleaseManifest
from app.services.diagnostics.reporting import safe_filename

from .common import (
    EXPORT_FORMATS,
    artifact_dir,
    canonical_json,
    identity_context,
    now_iso,
    require_choice,
    require_text,
    sha256_file,
    sha256_text,
)
from .feedback_incorporation_service import FeedbackIncorporationService
from .manifest_signing import document_without_signature
from .pilot_validation_service import PilotValidationService
from .release_readiness_service import ReleaseReadinessService
from .reporting import (
    pilot_report_filename,
    write_pilot_csv,
    write_pilot_html_report,
    write_pilot_json,
    write_pilot_pdf_report,
)


class DeploymentPackageService:
    ACTION_PERMISSIONS: ClassVar[dict[str, str]] = {
        "view": "release.view",
        "generate": "release.prepare",
    }

    def __init__(self, db_path=None, *, readiness=None, validation=None,
                 feedback=None, audit=None, rbac=None):
        self.db_path = db_path
        self.readiness = readiness or ReleaseReadinessService(db_path)
        self.audit = audit or self.readiness.audit
        self.rbac = rbac or self.readiness.rbac
        self.validation = validation or PilotValidationService(
            db_path, audit=self.audit, rbac=self.rbac
        )
        self.feedback = feedback or FeedbackIncorporationService(
            db_path, audit=self.audit, rbac=self.rbac, validation=self.validation
        )

    def _require(self, identity, action):
        permission = self.ACTION_PERMISSIONS[action]
        actor, role = identity_context(identity)
        try:
            self.rbac.require(role, permission)
        except PermissionError:
            self.audit.record_lifecycle(
                "release.blocked", actor=actor, role=role, target_type=action,
                target_id="", outcome="permission_denied", permission=permission,
            )
            raise
        return actor, role

    def _context(self, document):
        validation = self.validation.export_rows()
        return {
            "manifest": document,
            "validation": validation,
            "feedback": self.feedback.export_rows(),
            "limitations": validation.get("limitations") or [],
            "privacy_note": document.get("privacy_note", ""),
        }

    def generate(self, label, *, formats=None, identity=None):
        actor, role = self._require(identity, "generate")
        clean_label = require_text(label, "label", 120)
        formats = tuple(formats or EXPORT_FORMATS)
        for report_format in formats:
            require_choice(report_format, EXPORT_FORMATS, "format")
        evaluation = self.readiness.evaluate(identity=None, audit_event=False)
        document = self.readiness.build_document(clean_label, evaluation, actor=actor)
        directory = artifact_dir("release_packages", safe_filename(clean_label))
        context = self._context(document)
        files = []
        for report_format in formats:
            target = directory / pilot_report_filename(clean_label, report_format)
            if report_format == "html":
                write_pilot_html_report(context, target)
            elif report_format == "pdf":
                write_pilot_pdf_report(context, target)
            elif report_format == "json":
                write_pilot_json(context, target)
            else:
                write_pilot_csv(context, target)
            files.append({
                "format": report_format,
                "path": str(target),
                "sha256": sha256_file(target),
                "size_bytes": target.stat().st_size,
            })
        document["artifacts"] = files
        result = self.readiness.finalize_document(document, actor=actor, role=role)
        (directory / "manifest.json").write_text(
            canonical_json(result) + "\n", encoding="utf-8"
        )
        self.audit.record_lifecycle(
            "release.export_generated", actor=actor, role=role,
            target_type="release_package", target_id=result["id"],
            outcome=",".join(formats), evidence_ref=f"release_manifest:{result['id']}",
            files=[item["format"] for item in files],
        )
        return {**result, "files": files, "package_dir": str(directory)}

    def list_packages(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            return [
                row.to_dict() for row in session.query(ReleaseManifest)
                .order_by(ReleaseManifest.id.desc()).all()
            ]

    def verify_package(self, manifest_id, identity=None):
        actor, role = self._require(identity, "view")
        with get_session(self.db_path) as session:
            row = session.get(ReleaseManifest, manifest_id)
            if row is None:
                raise ValueError(f"release manifest {manifest_id} was not found")
            manifest = row.to_dict()
        document = manifest.get("document") or {}
        recomputed_checksum = sha256_text(canonical_json(document_without_signature(document)))
        document_checksum_ok = recomputed_checksum == row.checksum_sha256
        issues = []
        if not document_checksum_ok:
            issues.append("manifest_checksum_mismatch")
        for artifact in document.get("artifacts") or []:
            path = Path(artifact["path"])
            if not path.is_file():
                issues.append(f"missing:{artifact['format']}")
                continue
            if sha256_file(path) != artifact.get("sha256"):
                issues.append(f"checksum_mismatch:{artifact['format']}")
        signature = self.readiness.verify_signature(document, row.checksum_sha256)
        if signature["status"] == "failed":
            issues.append("signature_mismatch")
        status = "pass" if not issues else "fail"
        result = {
            "manifest_id": manifest_id,
            "status": status,
            "document_checksum_ok": document_checksum_ok,
            "recomputed_checksum_sha256": recomputed_checksum,
            "signature_status": signature["status"],
            "signature_verified": signature.get("verified", False),
            "issues": issues,
            "verified_at": now_iso(),
        }
        self.audit.record_lifecycle(
            "release.package_verified", actor=actor, role=role,
            target_type="release_manifest", target_id=manifest_id,
            outcome=status, evidence_ref=f"release_manifest:{manifest_id}",
            issues=issues, signature_status=signature["status"],
        )
        if signature["status"] == "verified":
            self.audit.record_lifecycle(
                "release.signature_verified", actor=actor, role=role,
                target_type="release_manifest", target_id=manifest_id,
                outcome="verified", evidence_ref=f"release_manifest:{manifest_id}",
                algorithm=signature["algorithm"],
            )
        elif signature["status"] == "failed":
            self.audit.record_lifecycle(
                "release.signature_failed", actor=actor, role=role,
                target_type="release_manifest", target_id=manifest_id,
                outcome="failed", evidence_ref=f"release_manifest:{manifest_id}",
                algorithm=signature["algorithm"],
            )
        return result


__all__ = ["DeploymentPackageService"]
