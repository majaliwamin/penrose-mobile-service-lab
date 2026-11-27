"""Phase 14 release-candidate readiness gates.

This extends the Phase 11 deployment preflight instead of replacing it. Every
gate is derived from stored records, real files, audit-chain verification or
explicitly unavailable evidence; a missing signal is never reported as a pass.
"""

import sqlite3
from pathlib import Path
from typing import ClassVar

from app import __version__
from app.core.database import get_session, session_scope
from app.models.pilot import ReleaseGateResult, ReleaseManifest
from app.models.security import BackupRecord
from app.services.quality.audit import QualityAuditService
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.deployment_readiness import EXPECTED_ALEMBIC_HEAD
from app.services.security.rbac_service import RBACService
from app.services.security.service import SecurityWorkspaceService

from .common import (
    PRIVACY_NOTE,
    PROJECT_ROOT,
    build_identity,
    canonical_json,
    gate,
    identity_context,
    now_iso,
    redact,
    sha256_file,
    sha256_text,
)
from .feedback_incorporation_service import FeedbackIncorporationService
from .manifest_signing import (
    ManifestSigningService,
    document_without_signature,
    signing_payload,
)
from .pilot_validation_service import (
    HARDWARE_REQUIRED_CASE_TYPES,
    PilotValidationService,
)


class ReleaseReadinessService:
    ACTION_PERMISSIONS: ClassVar[dict[str, str]] = {
        "view": "release.view",
        "prepare": "release.prepare",
    }

    DOCUMENT_FILES = (
        "README.md",
        "docs/PHASE11_IMPLEMENTATION.md",
        "docs/PHASE12_DASHBOARD.md",
        "docs/PHASE13_MULTI_TRANSPORT.md",
        "docs/PHASE14_RELEASE_CANDIDATE.md",
        "docs/RELEASE_HARDENING.md",
    )
    PACKAGE_FILES = (
        "scripts/launch_api.ps1",
        "scripts/launch_api.cmd",
        "scripts/run_tests.ps1",
        "scripts/build_package.ps1",
        "tools/build_release_artifacts.py",
        "MANIFEST.in",
        "pyproject.toml",
        "app/api/static/index.html",
    )

    def __init__(self, db_path=None, *, security=None, validation=None,
                 feedback=None, audit=None, rbac=None, signer=None):
        self.db_path = db_path
        self.security = security or SecurityWorkspaceService(db_path)
        self.audit = audit or getattr(self.security, "audit", None) or AdminAuditService(db_path)
        self.rbac = rbac or getattr(self.security, "rbac", None) or RBACService(db_path)
        self.validation = validation or PilotValidationService(
            db_path, audit=self.audit, rbac=self.rbac
        )
        self.feedback = feedback or FeedbackIncorporationService(
            db_path, audit=self.audit, rbac=self.rbac, validation=self.validation
        )
        self.signer = signer or ManifestSigningService()

    # --------------------------------------------------------------- internal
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

    def _migration_head(self):
        target = Path(self.security.readiness.db_path).expanduser()
        if not target.exists():
            return gate("migrations", "unavailable", "Database file does not exist.", "alembic://head")
        try:
            connection = sqlite3.connect(target)
            row = connection.execute(
                "SELECT version_num FROM alembic_version LIMIT 1"
            ).fetchone()
        except sqlite3.Error as exc:
            return gate("migrations", "unavailable", f"Alembic version is unreadable: {exc}", "alembic://head")
        finally:
            try:
                connection.close()
            except UnboundLocalError:
                pass
        if not row:
            return gate("migrations", "unavailable", "No alembic_version row was stamped.", "alembic://head")
        head = str(row[0])
        status = "pass" if head == EXPECTED_ALEMBIC_HEAD else "fail"
        return gate(
            "migrations", status,
            f"Database head {head}; expected {EXPECTED_ALEMBIC_HEAD}.",
            "alembic://head",
        )

    def _preflight(self):
        health = self.security.health()
        checks = health.get("checks", [])
        failed = [item["name"] for item in checks if item.get("status") == "fail"]
        warnings = [
            f"{item['name']}:{item.get('status')}" for item in checks
            if item.get("status") in {"warn", "info"}
        ]
        if failed:
            status = "fail"
        elif warnings:
            status = "warning"
        else:
            status = "pass"
        detail = f"Preflight {health.get('status')}; failed={failed}; advisory={warnings}."
        return gate("preflight", status, detail, "security://deployment-preflight")

    def _rbac_gate(self):
        auth = self.security.auth_status()
        mode = auth.get("auth_mode")
        configured = auth.get("status") == "configured" or mode == "authenticated"
        if configured:
            status = "pass"
            detail = f"Local administrator bootstrap complete; user_count={auth.get('user_count')}."
        elif mode == "legacy_local":
            status = "unavailable"
            detail = "Legacy local roles are in use; bootstrap a local administrator for RC evidence."
        else:
            status = "fail"
            detail = "Local administrator bootstrap is still required."
        return gate("rbac_admin_bootstrap", status, detail, "security://auth-status")

    def _backup_gate(self):
        with get_session(self.db_path) as session:
            row = (
                session.query(BackupRecord)
                .order_by(BackupRecord.id.desc()).first()
            )
            record = row.to_dict() if row else None
        if not record:
            return gate("backup_restore", "not_run", "No backup record exists.", "backup://latest")
        manifest_path = Path(record["package_path"]) / "manifest.json"
        try:
            checksum_matches = manifest_path.exists() and sha256_file(manifest_path) == record["checksum_sha256"]
        except OSError as exc:
            checksum_matches = False
            detail = f"Backup manifest could not be read: {exc}"
        else:
            detail = (
                f"Backup {record['status']} checksum_matches={checksum_matches}; "
                f"db_version={record.get('db_version')}."
            )
        if not checksum_matches:
            return gate("backup_restore", "fail", detail, "backup://latest")
        events = self.security.audit_events(limit=500)
        validated = any(
            item.get("action") == "backup.validated"
            and str(item.get("target_id")) == str(record["id"])
            and item.get("outcome") == "verified"
            for item in events
        )
        restored = record["status"] == "restored" or any(
            item.get("action") == "backup.restored"
            and str(item.get("target_id")) == str(record["id"])
            and item.get("outcome") == "restored"
            for item in events
        )
        detail += f"; validated={validated}, restored={restored}."
        if restored or validated:
            status = "pass"
        else:
            status = "warning"
        return gate("backup_restore", status, detail, "backup://latest")

    def _audit_gate(self):
        security_chain = self.security.verify_audit()
        quality_chain = QualityAuditService(self.db_path).verify_chain()
        statuses = [security_chain.get("status"), quality_chain.get("status")]
        if "failed" in statuses:
            status = "fail"
        elif "verified" in statuses:
            # An empty secondary chain is normal when no Phase 10 audit events
            # exist; the verified chain still provides real integrity evidence.
            status = "pass"
        else:
            status = "unavailable"
        detail = (
            f"security_chain={statuses[0]}, quality_chain={statuses[1]}, "
            f"verified={security_chain.get('verified_count')}/{quality_chain.get('verified_count')}."
        )
        return gate("audit_integrity", status, detail, "audit://chains")

    def _status_gate(self, name, counts, *, evidence_ref, missing_status="not_run"):
        if not counts:
            return gate(name, missing_status, "No evidence was recorded for this gate.", evidence_ref)
        if "fail" in counts:
            return gate(name, "fail", f"Recorded failures: {counts}.", evidence_ref)
        if "blocked" in counts:
            return gate(name, "blocked", f"Recorded blockers: {counts}.", evidence_ref)
        if "unavailable" in counts:
            return gate(name, "unavailable", f"Recorded unavailable evidence: {counts}.", evidence_ref)
        if "not_run" in counts or "warning" in counts:
            return gate(name, "warning", f"Incomplete or warning evidence: {counts}.", evidence_ref)
        return gate(name, "pass", f"All recorded evidence passed: {counts}.", evidence_ref)

    def _hardware_gate(self, summary):
        """Only a complete, evidence-backed Android hardware checklist can pass."""
        category_counts = dict((summary.get("category_status_counts") or {}).get("hardware") or {})
        case_counts = dict(summary.get("case_type_status_counts") or {})
        evidence_ref = "validation://category/hardware"
        if not category_counts or set(category_counts) == {"not_run"}:
            return gate(
                "hardware_pilot", "not_run",
                "No physical Android pilot result was recorded. Hardware validation is not claimed.",
                evidence_ref,
            )
        recorded = {}
        missing = []
        for case_type in HARDWARE_REQUIRED_CASE_TYPES:
            counts = dict(case_counts.get(case_type) or {})
            observed = {key: value for key, value in counts.items() if key != "not_run"}
            if not observed:
                missing.append(case_type)
                continue
            recorded.update(observed)
        if "fail" in recorded:
            return gate("hardware_pilot", "fail", f"Recorded failures: {recorded}.", evidence_ref)
        if "blocked" in recorded:
            return gate("hardware_pilot", "blocked", f"Recorded blockers: {recorded}.", evidence_ref)
        if "unavailable" in recorded:
            return gate(
                "hardware_pilot", "unavailable",
                f"Recorded unavailable evidence: {recorded}. Missing: {missing}.", evidence_ref,
            )
        if missing or "not_run" in category_counts or "warning" in recorded:
            status = "not_run" if len(missing) == len(HARDWARE_REQUIRED_CASE_TYPES) else "warning"
            return gate(
                "hardware_pilot", status,
                f"Incomplete hardware evidence: recorded={recorded}; missing={missing}; "
                f"category_counts={category_counts}.",
                evidence_ref,
            )
        return gate(
            "hardware_pilot", "pass",
            f"All required hardware checklist cases have recorded evidence: {recorded}.",
            evidence_ref,
        )

    def _signing_gate(self):
        status = self.signer.status()
        if status.get("configured"):
            return gate(
                "external_signing", "pass",
                f"{status['algorithm']} is configured via {status['key_ref']}; key value masked.",
                "signing://manifest",
            )
        return gate(
            "external_signing", "unavailable",
            "No external signing key is configured; only local SHA-256 hash chains exist.",
            "signing://manifest",
        )

    def _validation_gates(self, summary):
        all_statuses = dict(summary.get("status_counts") or {})
        validation_gate = self._status_gate(
            "validation_evidence", all_statuses,
            evidence_ref="validation://items", missing_status="not_run",
        )
        return validation_gate, self._hardware_gate(summary)

    def _feedback_gate(self):
        summary = self.feedback.evidence_summary()
        if not summary.get("pilot_feedback"):
            return gate(
                "feedback_incorporation", "not_run",
                f"No pilot feedback recorded; case feedback rows={summary.get('case_feedback')}.",
                "feedback://phase14",
            )
        statuses = dict(summary.get("status_counts") or {})
        if statuses.get("open"):
            return gate(
                "feedback_incorporation", "warning",
                f"Feedback awaiting disposition: {statuses}.",
                "feedback://phase14",
            )
        return gate(
            "feedback_incorporation", "pass",
            f"Feedback status counts: {statuses}.", "feedback://phase14",
        )

    def _tests_gate(self, summary):
        counts = dict((summary.get("category_status_counts") or {}).get("test") or {})
        return self._status_gate(
            "tests", counts, evidence_ref="validation://category/test",
            missing_status="not_run",
        )

    def _docs_gate(self):
        missing = [
            str(Path(relative)) for relative in self.DOCUMENT_FILES
            if not (PROJECT_ROOT / relative).is_file()
        ]
        if missing:
            return gate("docs", "warning", f"Missing documentation: {missing}.", "docs://")
        return gate("docs", "pass", f"All {len(self.DOCUMENT_FILES)} required documents exist.", "docs://")

    def _packaging_gate(self):
        missing = [
            relative for relative in self.PACKAGE_FILES
            if not (PROJECT_ROOT / relative).exists()
        ]
        pyproject = (PROJECT_ROOT / "pyproject.toml").read_text(encoding="utf-8")
        if "package-data" not in pyproject:
            missing.append("pyproject.toml:[tool.setuptools.package-data]")
        if missing:
            return gate("packaging", "warning", f"Missing packaging evidence: {missing}.", "packaging://")
        return gate("packaging", "pass", "Windows launch scripts, manifest and static UI asset are present.", "packaging://")

    def _blockers_gate(self, summary):
        blockers = summary.get("blockers") or {}
        if blockers.get("open"):
            return gate(
                "blockers_waivers", "blocked",
                f"Open release blockers: {blockers}.", "release://blockers",
            )
        if blockers.get("waived"):
            return gate(
                "blockers_waivers", "warning",
                f"Waived blockers remain documented: {blockers}.", "release://blockers",
            )
        return gate("blockers_waivers", "pass", "No open or waived blockers.", "release://blockers")

    # -------------------------------------------------------------- evaluation
    def evaluate(self, identity=None, *, audit_event=True):
        if identity is not None:
            actor, role = self._require(identity, "view")
        else:
            actor, role = "release-service", "system"
        summary = self.validation.evidence_summary()
        validation_gate, hardware_gate = self._validation_gates(summary)
        identity = build_identity()
        signing = self.signer.status()
        checks = [
            self._migration_head(),
            self._preflight(),
            self._rbac_gate(),
            self._backup_gate(),
            self._audit_gate(),
            validation_gate,
            hardware_gate,
            self._feedback_gate(),
            self._tests_gate(summary),
            self._docs_gate(),
            self._packaging_gate(),
            self._signing_gate(),
            self._blockers_gate(summary),
        ]
        statuses = [item["status"] for item in checks]
        if any(item in {"fail", "blocked"} for item in statuses):
            overall = "blocked"
        elif any(item in {"warning", "unavailable", "not_run"} for item in statuses):
            overall = "passed_with_warnings"
        else:
            overall = "passed"
        result = {
            "generated_at": now_iso(),
            "app_version": __version__,
            "release_candidate": identity["release_candidate"],
            "build_id": identity["build_id"],
            "commit_hash": identity["commit_hash"],
            "commit_source": identity["commit_source"],
            "commit_reason": identity["commit_reason"],
            "schema_version": EXPECTED_ALEMBIC_HEAD,
            "signing_status": signing["status"],
            "overall_status": overall,
            "ready": overall == "passed",
            "checks": checks,
            "blocking_checks": [
                item["name"] for item in checks if item["status"] in {"fail", "blocked"}
            ],
            "incomplete_checks": [
                item["name"] for item in checks
                if item["status"] in {"warning", "unavailable", "not_run"}
            ],
            "evidence_counts": summary,
            "privacy_note": PRIVACY_NOTE,
        }
        if audit_event:
            self.audit.record_lifecycle(
                "release.gates_evaluated", actor=actor, role=role,
                target_type="release_gates", target_id="latest", outcome=overall,
                evidence_ref="release://gates",
            )
        return result

    def build_document(self, label, evaluation, *, actor="local-user"):
        redacted_label = redact(label, 120) or "release-candidate"
        identity = build_identity()
        return {
            "format": "penrose-release-manifest-v1",
            "label": redacted_label,
            "release_candidate": identity["release_candidate"],
            "app_version": identity["app_version"],
            "build_id": identity["build_id"],
            "commit_hash": identity["commit_hash"],
            "commit_source": identity["commit_source"],
            "commit_reason": identity["commit_reason"],
            "schema_version": EXPECTED_ALEMBIC_HEAD,
            "generated_at": evaluation["generated_at"],
            "generated_by": actor,
            "overall_status": evaluation["overall_status"],
            "ready": evaluation["ready"],
            "blocking_checks": evaluation["blocking_checks"],
            "incomplete_checks": evaluation["incomplete_checks"],
            "gates": evaluation["checks"],
            "evidence_counts": evaluation["evidence_counts"],
            "artifacts": [],
            "privacy_note": evaluation["privacy_note"],
            "safety": (
                "Read-only release evidence. No device modification, flashing, IMEI tracking, "
                "carrier lookup or external telemetry is performed."
            ),
        }

    def finalize_document(self, document, *, actor="local-user", role="system"):
        checksum = sha256_text(canonical_json(document_without_signature(document)))
        signature = self.signer.sign(signing_payload(document, checksum))
        document["signature"] = signature
        document["checksum_sha256"] = checksum
        document_json = canonical_json(document)
        status = "ready" if document.get("ready") else "blocked"
        with session_scope(self.db_path) as session:
            manifest = ReleaseManifest(
                label=document["label"], app_version=document["app_version"],
                schema_version=document["schema_version"], status=status,
                generated_by=actor, document_json=document_json,
                checksum_sha256=checksum,
                gate_summary_json=canonical_json({
                    "overall_status": document["overall_status"],
                    "ready": document["ready"],
                    "blocking_checks": document["blocking_checks"],
                    "incomplete_checks": document["incomplete_checks"],
                }),
                blocker_count=int(document["evidence_counts"].get("blockers", {}).get("open", 0)),
            )
            session.add(manifest)
            session.flush()
            for item in document.get("gates", []):
                session.add(ReleaseGateResult(
                    manifest_id=manifest.id, name=item["name"], status=item["status"],
                    detail_redacted=item["detail"], evidence_ref=item["evidence_ref"],
                    actor=actor,
                ))
            result = {**manifest.to_dict(), "document": document}
        self.audit.record_lifecycle(
            "release.manifest_generated", actor=actor, role=role,
            target_type="release_manifest", target_id=result["id"],
            outcome=status, evidence_ref=f"release_manifest:{result['id']}",
            signature_status=signature["status"], checksum_sha256=checksum,
        )
        if signature["status"] == "signed":
            self.audit.record_lifecycle(
                "release.manifest_signed", actor=actor, role=role,
                target_type="release_manifest", target_id=result["id"],
                outcome="signed", evidence_ref=f"release_manifest:{result['id']}",
                algorithm=signature["algorithm"], key_ref=signature["key_ref"],
            )
        return result

    def verify_signature(self, document, checksum):
        """Verify optional external authenticity for a stored manifest document."""
        return self.signer.verify(signing_payload(document, checksum), document.get("signature") or {})

    def generate_manifest(self, label, identity=None):
        actor, role = self._require(identity, "prepare")
        evaluation = self.evaluate(identity=None, audit_event=False)
        document = self.build_document(label, evaluation, actor=actor)
        return self.finalize_document(document, actor=actor, role=role)

    def list_manifests(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            return [
                row.to_dict() for row in session.query(ReleaseManifest)
                .order_by(ReleaseManifest.id.desc()).all()
            ]

    def get_manifest(self, manifest_id, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            manifest = session.get(ReleaseManifest, manifest_id)
            if manifest is None:
                raise ValueError(f"release manifest {manifest_id} was not found")
            gates = (
                session.query(ReleaseGateResult)
                .filter(ReleaseGateResult.manifest_id == manifest_id)
                .order_by(ReleaseGateResult.id).all()
            )
            return {**manifest.to_dict(), "gates": [row.to_dict() for row in gates]}

    def snapshot(self, identity=None):
        self._require(identity, "view")
        return {
            "readiness": self.evaluate(identity=None, audit_event=False),
            "manifests": self.list_manifests(identity=None),
        }


__all__ = ["ReleaseReadinessService"]
