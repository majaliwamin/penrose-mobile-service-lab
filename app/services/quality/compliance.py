"""Compliance completeness, redacted audit timelines and integrity-bound exports.

Historical audit records are never rewritten. Exports are permission-aware,
require explicit redaction acknowledgement and carry a SHA-256 integrity
manifest. Missing artifacts are reported, never inferred.
"""

import csv
import hashlib
import json
from datetime import UTC, datetime

from app.core.audit import AuditService
from app.core.config import data_dir
from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import mask_identifier, redact_text

from .audit import QualityAuditService
from .redaction_service import export_privacy_note, safe_text
from .reporting import (
    quality_report_filename,
    write_quality_html_report,
    write_quality_pdf_report,
)

REQUIRED_ARTIFACTS = (
    "device_identification", "phase8_diagnostics", "preflight", "confirmation",
    "execution_audit", "post_repair_verification", "qa_signoff",
)
EXPORT_FORMATS = ("html", "pdf", "json", "csv")


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


class ComplianceReportingService:
    """Compliance checks and evidence exports over stored Phase 8/9/10 data."""

    def __init__(self, db_path=None, audit=None, diagnostics=None, repair=None, qa=None):
        self.db_path = db_path
        self.audit = audit or QualityAuditService(db_path)
        self.legacy_audit = AuditService(db_path)
        self.diagnostics = diagnostics
        self.repair = repair
        self.qa = qa
        self._similar_service = None

    def capabilities(self):
        return {
            "required_artifacts": list(REQUIRED_ARTIFACTS),
            "formats": list(EXPORT_FORMATS),
            "privacy_note": export_privacy_note(),
            "rules": [
                "Compliance exports require role compliance or qa_lead.",
                "Redaction acknowledgement is mandatory before export.",
                "Historical audit rows are never mutated; corrections are appended.",
                "Integrity manifests record SHA-256 for each exported file.",
            ],
        }

    def _require(self, role):
        from .qa_workflow import ROLE_PERMISSIONS

        if "compliance" not in ROLE_PERMISSIONS.get(str(role or "").lower(), set()):
            raise PermissionError(
                f"role '{role}' cannot export compliance packages; requires compliance or qa_lead"
            )

    # --------------------------------------------------------------- completeness
    def completeness(self, repair_record_id):
        from app.models.diagnostics import (
            DiagnosticSession,
            RepairRecord,
            ReportArtifact,
        )
        from app.models.quality import QADefect, QAReview, QASignoff
        from app.models.repair import (
            RepairConfirmation,
            RepairPlan,
            RepairPreflight,
            RepairStepExecution,
            RepairVerification,
        )

        repair_record_id = int(repair_record_id)
        with get_session(self.db_path) as session:
            record = session.get(RepairRecord, repair_record_id)
            if record is None:
                return None
            plans = (
                session.query(RepairPlan).filter_by(repair_record_id=repair_record_id)
                .order_by(RepairPlan.created_at.desc()).all()
            )
            sessions = (
                session.query(DiagnosticSession).filter_by(repair_record_id=repair_record_id).all()
            )
            plan_ids = [row.id for row in plans]
            preflights = (
                session.query(RepairPreflight).filter(RepairPreflight.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            confirmations = (
                session.query(RepairConfirmation).filter(RepairConfirmation.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            steps = (
                session.query(RepairStepExecution).filter(RepairStepExecution.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            verifications = (
                session.query(RepairVerification).filter_by(repair_record_id=repair_record_id).all()
            )
            reviews = session.query(QAReview).filter_by(repair_record_id=repair_record_id).all()
            signoffs = session.query(QASignoff).filter_by(repair_record_id=repair_record_id).all()
            defects = session.query(QADefect).filter_by(repair_record_id=repair_record_id).all()
            repair_reports = (
                session.query(ReportArtifact).filter_by(repair_record_id=repair_record_id).all()
            )
            modifying_actions = any(
                str(item.get("operation_id") or item.get("action") or "").startswith(("device.", "firmware."))
                for plan in plans for item in (_loads(plan.actions_json) or [])
            )

        def item(name, present, ref, detail):
            return {
                "name": name,
                "status": "present" if present else "missing",
                "evidence_ref": ref,
                "detail": detail,
                "required": True,
            }

        checks = []
        checks.append(item(
            "device_identification",
            bool(record.device_identifier or (plans and plans[0].device_serial_masked)),
            f"repair_record:{repair_record_id}",
            "Device identifier or masked serial present." if (record.device_identifier or plans)
            else "No device identity is stored.",
        ))
        checks.append(item(
            "phase8_diagnostics", bool(sessions),
            f"diagnostic_session:{sessions[0].id}" if sessions else None,
            f"{len(sessions)} linked diagnostic session(s)." if sessions else "No diagnostic session is linked.",
        ))
        checks.append(item(
            "preflight", bool(preflights),
            f"repair_preflight:{preflights[0].id}" if preflights else None,
            f"{len(preflights)} preflight record(s)." if preflights else "No Phase 9 preflight is recorded.",
        ))
        checks.append(item(
            "confirmation",
            (not modifying_actions) or bool(confirmations),
            f"repair_confirmation:{confirmations[0].id}" if confirmations else None,
            "Modifying action confirmation recorded." if confirmations else (
                "No modifying action is declared; confirmation not applicable." if not modifying_actions
                else "Modifying actions are declared but no confirmation is recorded."
            ),
        ))
        checks.append(item(
            "execution_audit", bool(steps),
            f"repair_step:{steps[0].id}" if steps else None,
            f"{len(steps)} step execution record(s)." if steps else "No step execution is recorded.",
        ))
        checks.append(item(
            "post_repair_verification", bool(verifications),
            f"repair_verification:{verifications[0].id}" if verifications else None,
            f"Verdict: {verifications[0].verdict}" if verifications else "No post-repair verification is recorded.",
        ))
        qa_required = bool(verifications) or bool(reviews)
        checks.append({
            "name": "qa_signoff",
            "status": "present" if signoffs else ("missing" if qa_required else "not_applicable"),
            "evidence_ref": f"qa_signoff:{signoffs[0].id}" if signoffs else None,
            "detail": (
                f"{len(signoffs)} QA signoff(s)." if signoffs else
                "QA signoff required because verification or QA review exists." if qa_required else
                "No QA signoff is required for this case."
            ),
            "required": qa_required,
        })
        missing = [row["name"] for row in checks if row["required"] and row["status"] == "missing"]
        evidence_present = bool(sessions or plans or steps or verifications or reviews or signoffs)
        if missing:
            overall = "incomplete" if evidence_present else "insufficient_data"
        elif not evidence_present:
            overall = "insufficient_data"
        else:
            overall = "complete"
        return {
            "status": "ok" if overall != "insufficient_data" else "insufficient_data",
            "repair_record_id": repair_record_id,
            "reference": record.reference,
            "device": mask_identifier(record.device_identifier) if record.device_identifier else None,
            "overall": overall,
            "missing": missing,
            "checks": checks,
            "optional": {
                "phase8_report_artifacts": len(repair_reports),
                "qa_reviews": len(reviews),
                "open_defects": sum(1 for row in defects if row.status == "open"),
            },
            "message": (
                "No repair artifacts were found; no compliance status was inferred."
                if overall == "insufficient_data" else
                "Missing required artifacts: " + ", ".join(missing) if missing
                else "All required artifacts are present."
            ),
        }

    # ------------------------------------------------------------------ timeline
    def audit_timeline(self, repair_record_id, limit=500):
        from app.models.diagnostics import DiagnosticSession, RepairRecord
        from app.models.quality import (
            QAChecklistItem,
            QADefect,
            QAOverride,
            QAReview,
            QASignoff,
        )
        from app.models.repair import (
            RepairConfirmation,
            RepairPlan,
            RepairPreflight,
            RepairStepExecution,
            RepairVerification,
        )

        repair_record_id = int(repair_record_id)
        with get_session(self.db_path) as session:
            record = session.get(RepairRecord, repair_record_id)
            if record is None:
                return None
            plans = (
                session.query(RepairPlan).filter_by(repair_record_id=repair_record_id).all()
            )
            sessions = (
                session.query(DiagnosticSession).filter_by(repair_record_id=repair_record_id).all()
            )
            plan_ids = {row.id for row in plans}
            session_ids = {row.id for row in sessions}
            verifications = (
                session.query(RepairVerification).filter_by(repair_record_id=repair_record_id).all()
            )
            reviews = session.query(QAReview).filter_by(repair_record_id=repair_record_id).all()
            review_ids = {row.id for row in reviews}
            preflights = (
                session.query(RepairPreflight).filter(RepairPreflight.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            confirmations = (
                session.query(RepairConfirmation).filter(RepairConfirmation.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            steps = (
                session.query(RepairStepExecution).filter(RepairStepExecution.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            signoffs = session.query(QASignoff).filter_by(repair_record_id=repair_record_id).all()
            defects = session.query(QADefect).filter_by(repair_record_id=repair_record_id).all()
            overrides = session.query(QAOverride).filter_by(repair_record_id=repair_record_id).all()
            items = (
                session.query(QAChecklistItem).filter(QAChecklistItem.review_id.in_(review_ids)).all()
                if review_ids else []
            )
            # Legacy append-only audit events (Phase 7/8/9).
            from app.models.audit import AuditEvent

            legacy_rows = session.query(AuditEvent).order_by(AuditEvent.timestamp).limit(limit).all()

        entries = []

        def add(timestamp, source, action, actor, evidence_ref, outcome, details=None):
            entries.append({
                "timestamp": timestamp.isoformat() if hasattr(timestamp, "isoformat") else str(timestamp or ""),
                "source": source,
                "action": str(action or ""),
                "actor": str(actor or "unknown")[:80],
                "evidence_ref": evidence_ref or "",
                "outcome": str(outcome or "recorded")[:40],
                "details": redact_text(_dumps(details or {}))[:1000],
            })

        entity_ids = (
            {f"repair_record:{repair_record_id}", str(repair_record_id)}
            | {f"repair_plan:{item}" for item in plan_ids}
            | {f"diagnostic_session:{item}" for item in session_ids}
            | {f"qa_review:{item}" for item in review_ids}
        )
        for row in legacy_rows:
            details = _loads(row.details_json) or {}
            matches = (
                row.entity_id == str(repair_record_id)
                or details.get("repair_record_id") == repair_record_id
                or f"{row.entity_type}:{row.entity_id}" in entity_ids
            )
            if matches:
                add(row.timestamp, "phase7_8_9_audit", row.action, row.actor,
                    f"{row.entity_type}:{row.entity_id}" if row.entity_id else row.entity_type,
                    details.get("status") or details.get("verdict") or "recorded", details)

        for row in self.audit.list_events(repair_record_id=repair_record_id, limit=limit):
            add(row["timestamp"], "phase10_audit", row["action"], row["actor"],
                row["evidence_ref"], row["outcome"], row["details"])

        for row in sessions:
            add(row.created_at, "phase8_record", "diagnostic_session_recorded", "local-technician",
                f"diagnostic_session:{row.id}", row.status)
        for row in plans:
            add(row.created_at, "phase9_record", "repair_plan_created", row.actor,
                f"repair_plan:{row.id}", row.status)
        for row in preflights:
            add(row.created_at, "phase9_record", "repair_preflight_recorded", row.actor,
                f"repair_preflight:{row.id}", row.status)
        for row in confirmations:
            add(row.created_at, "phase9_record", "repair_confirmation_recorded", row.actor,
                f"repair_confirmation:{row.id}", row.status)
        for row in steps:
            add(row.started_at, "phase9_record", "repair_step_executed", row.actor,
                f"repair_step:{row.id}", row.status)
        for row in verifications:
            add(row.created_at, "phase9_record", "repair_verification_recorded", row.actor,
                f"repair_verification:{row.id}", row.verdict)
        for row in reviews:
            add(row.created_at, "phase10_record", "qa_review_created", row.actor,
                f"qa_review:{row.id}", row.status)
        for row in items:
            add(row.updated_at or row.created_at, "phase10_record", "qa_checklist_item", row.actor,
                f"qa_checklist_item:{row.id}", row.status)
        for row in signoffs:
            add(row.created_at, "phase10_record", "qa_signoff", row.actor,
                f"qa_signoff:{row.id}", row.decision)
        for row in defects:
            add(row.created_at, "phase10_record", "qa_defect", row.actor,
                f"qa_defect:{row.id}", row.status)
        for row in overrides:
            add(row.created_at, "phase10_record", "qa_override", row.actor,
                f"qa_override:{row.id}", row.new_status)

        entries.sort(key=lambda item: item["timestamp"])
        return {
            "status": "ok" if entries else "no_audit_events",
            "repair_record_id": repair_record_id,
            "reference": record.reference,
            "record_count": len(entries[:limit]),
            "chain_verification": self.audit.verify_chain(),
            "events": entries[:limit],
            "message": None if entries else "No Phase 8/9/10 audit events are stored for this case.",
        }

    # -------------------------------------------------------------------- exports
    def export_package(self, *, scope_type, scope_value, formats, actor="local-user",
                       role="compliance", redaction_acknowledged=False,
                       date_from=None, date_to=None):
        from app.core.database import get_session as db_session
        from app.models.diagnostics import RepairRecord

        self._require(role)
        if not redaction_acknowledged:
            raise ValueError("redaction_acknowledged must be true before an export is generated")
        scope_type = str(scope_type).lower()
        if scope_type not in {"case", "range"}:
            raise ValueError("scope_type must be case or range")
        requested = [str(item).lower() for item in (formats or [])]
        if not requested or any(item not in EXPORT_FORMATS for item in requested):
            raise ValueError(f"formats must be a non-empty subset of {', '.join(EXPORT_FORMATS)}")
        requested = list(dict.fromkeys(requested))
        if date_from and date_to and str(date_from) > str(date_to):
            raise ValueError("date_from must not be after date_to")
        actor = safe_text(actor or "local-user", 80)

        with db_session(self.db_path) as session:
            query = session.query(RepairRecord)
            if scope_type == "case":
                query = query.filter_by(id=int(scope_value))
            else:
                if date_from:
                    query = query.filter(RepairRecord.created_at >= str(date_from))
                if date_to:
                    query = query.filter(RepairRecord.created_at <= str(date_to) + "T23:59:59")
            records = query.order_by(RepairRecord.created_at).all()
            record_ids = [row.id for row in records]
            references = {row.id: row.reference for row in records}

        filters = {
            "scope_type": scope_type,
            "scope_value": str(scope_value),
            "date_from": date_from,
            "date_to": date_to,
            "formats": requested,
        }
        cases = []
        timelines = []
        qa_details = []
        similar_details = []
        missing_total = 0
        for record_id in record_ids:
            completeness = self.completeness(record_id)
            missing_total += len(completeness["missing"]) if completeness else 0
            qa = self._latest_qa(record_id)
            signoffs = (qa or {}).get("signoffs") or []
            qa_status = signoffs[0]["decision"] if signoffs else (
                (qa or {}).get("review", {}).get("status", "not_reviewed") if qa else "not_reviewed"
            )
            cases.append({
                "reference": references[record_id],
                "repair_record_id": record_id,
                "completeness": completeness["overall"] if completeness else "insufficient_data",
                "qa_status": qa_status,
            })
            timeline = self.audit_timeline(record_id)
            timelines.extend(timeline["events"] if timeline else [])
            if qa:
                qa_details.append(qa)
            case_index = self._case_for_record(record_id)
            if case_index and self._similar_service:
                similar = self._similar_service.similar_cases(case_index["id"], limit=3)
                if similar and similar.get("suggestions"):
                    similar_details.extend(similar["suggestions"])
        timelines.sort(key=lambda item: item["timestamp"])
        record_counts = {
            "cases": len(cases),
            "timeline_events": len(timelines),
            "qa_reviews": len(qa_details),
            "historical_patterns": len(similar_details),
            "missing_artifacts": missing_total,
        }
        generated_at = datetime.now(UTC).isoformat()
        scope = {"type": scope_type, "value": str(scope_value)}
        context = {
            "title": "Penrose compliance evidence package",
            "generated_at": generated_at,
            "scope": scope,
            "filters": filters,
            "record_counts": record_counts,
            "cases": cases,
            "timeline": timelines,
            "qa": qa_details[0] if qa_details else {},
            "similar": {"suggestions": similar_details,
                        "label": "Historical patterns only; not confirmed diagnoses or guaranteed fixes."},
            "analytics": {"status": "not_included", "message": "Analytics are available from /api/quality/analytics."},
            "manifest": {"algorithm": "sha256", "status": "see_json_manifest",
                         "note": "File checksums are recorded in the JSON manifest and export row."},
            "privacy_note": export_privacy_note(),
        }

        target_dir = data_dir() / "compliance_exports"
        target_dir.mkdir(parents=True, exist_ok=True)
        stem = quality_report_filename(scope_type, scope_value, "package")
        paths = {}
        try:
            if "html" in requested:
                paths["html"] = write_quality_html_report(context, target_dir / f"{stem}.html")
            if "pdf" in requested:
                paths["pdf"] = write_quality_pdf_report(context, target_dir / f"{stem}.pdf")
            if "csv" in requested:
                csv_path = target_dir / f"{stem}.csv"
                with csv_path.open("w", encoding="utf-8", newline="") as handle:
                    writer = csv.writer(handle)
                    writer.writerow(["timestamp", "source", "action", "actor", "evidence_ref", "outcome", "details"])
                    for row in timelines:
                        writer.writerow([row["timestamp"], row["source"], row["action"], row["actor"],
                                         row["evidence_ref"], row["outcome"], row["details"]])
                    if not timelines:
                        writer.writerow(["", "", "no_audit_events", "", "", "insufficient_data", ""])
                paths["csv"] = csv_path
            checksums = {
                key: {"filename": path.name, "sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
                      "size_bytes": path.stat().st_size}
                for key, path in paths.items()
            }
            manifest = {
                "algorithm": "sha256",
                "generated_at": generated_at,
                "scope": scope,
                "filters": filters,
                "record_counts": record_counts,
                "files": checksums,
                "privacy_note": export_privacy_note(),
                "self_checksum_note": "The JSON file checksum is stored in the compliance_exports row.",
            }
            context["manifest"] = manifest
            if "json" in requested:
                json_path = target_dir / f"{stem}.json"
                json_path.write_text(json.dumps(context, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
                paths["json"] = json_path
                manifest["files"]["json"] = {
                    "filename": json_path.name,
                    "sha256": "see compliance_exports.checksum_sha256",
                    "size_bytes": json_path.stat().st_size,
                }
            manifest_digest = hashlib.sha256(_dumps(manifest).encode("utf-8")).hexdigest()
            with session_scope(self.db_path) as session:
                from app.models.quality import ComplianceExport

                row = ComplianceExport(
                    actor=actor, role=role, scope_type=scope_type,
                    scope_value=str(scope_value), formats_json=_dumps(requested),
                    filters_json=_dumps(filters), record_counts_json=_dumps(record_counts),
                    redaction_acknowledged=True, manifest_json=_dumps(manifest),
                    checksum_sha256=manifest_digest, status="completed",
                )
                session.add(row)
                session.flush()
                export_id = row.id
                if "json" in paths:
                    manifest["files"]["json"]["sha256"] = hashlib.sha256(paths["json"].read_bytes()).hexdigest()
                    row.checksum_sha256 = hashlib.sha256(_dumps(manifest).encode("utf-8")).hexdigest()
                    row.manifest_json = _dumps(manifest)
                result = row.to_dict()
        except Exception as exc:
            with session_scope(self.db_path) as session:
                from app.models.quality import ComplianceExport

                row = ComplianceExport(
                    actor=actor, role=role, scope_type=scope_type,
                    scope_value=str(scope_value), formats_json=_dumps(requested),
                    filters_json=_dumps(filters), status="failed",
                    error_redacted=safe_text(f"{type(exc).__name__}: {exc}"),
                )
                session.add(row)
                session.flush()
                export_id = row.id
                result = row.to_dict()
            self.audit.record(
                "compliance.export_failed", actor=actor, role=role,
                evidence_ref=f"compliance_export:{export_id}", outcome="failed",
                scope_type=scope_type, scope_value=str(scope_value),
            )
            raise
        self.audit.record(
            "compliance.export_generated", actor=actor, role=role,
            evidence_ref=f"compliance_export:{export_id}", outcome="completed",
            formats=requested, record_counts=record_counts, manifest_digest=result["checksum_sha256"],
        )
        return {
            **result,
            "paths": {key: str(path.resolve()) for key, path in paths.items()},
            "privacy_note": export_privacy_note(),
        }

    def list_exports(self, limit=50):
        from app.models.quality import ComplianceExport

        with get_session(self.db_path) as session:
            rows = (
                session.query(ComplianceExport)
                .order_by(ComplianceExport.created_at.desc()).limit(limit).all()
            )
            return [row.to_dict() for row in rows]

    def _latest_qa(self, repair_record_id):
        if self.qa is None:
            return None
        reviews = self.qa.list_reviews(repair_record_id=repair_record_id, limit=1)
        if not reviews:
            return None
        return self.qa.review_detail(reviews[0]["id"])

    def _case_for_record(self, repair_record_id):
        from app.models.quality import CaseIndex

        with get_session(self.db_path) as session:
            row = (
                session.query(CaseIndex).filter_by(repair_record_id=int(repair_record_id)).first()
            )
            return row.to_dict() if row else None

    def set_case_intelligence(self, service):
        """Attach the optional case engine used to cite patterns in exports."""
        self._similar_service = service
        return self


__all__ = ["EXPORT_FORMATS", "REQUIRED_ARTIFACTS", "ComplianceReportingService"]
