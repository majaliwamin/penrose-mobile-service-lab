"""Facade for Phase 10 quality assurance, case intelligence and compliance.

The facade composes independent services over the existing Phase 8/9
facades. It is strictly read-only with respect to devices: no command gateway,
flash operation or destructive adapter is available from this module.
"""

from datetime import UTC, datetime

from app.core.database import init_db
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.repair import RepairWorkspaceService

from .analytics import OperationalAnalyticsService
from .audit import QualityAuditService
from .case_intelligence import CaseIntelligenceService
from .compliance import ComplianceReportingService
from .qa_workflow import QAWorkflowService
from .redaction_service import PHASE10_REDACTION_RULES, export_privacy_note


class QualityWorkspaceService:
    """Shared Phase 10 entry point for API, browser and desktop clients."""

    def __init__(self, db_path=None, diagnostics=None, repair=None):
        self.db_path = db_path
        init_db(db_path)
        self.diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
        self.repair = repair or RepairWorkspaceService(
            db_path, diagnostics=self.diagnostics
        )
        self.audit = QualityAuditService(db_path)
        self.qa = QAWorkflowService(
            db_path, audit=self.audit, diagnostics=self.diagnostics, repair=self.repair
        )
        self.cases = CaseIntelligenceService(
            db_path, audit=self.audit, diagnostics=self.diagnostics, repair=self.repair
        )
        self.compliance = ComplianceReportingService(
            db_path, audit=self.audit, diagnostics=self.diagnostics,
            repair=self.repair, qa=self.qa,
        ).set_case_intelligence(self.cases)
        self.analytics = OperationalAnalyticsService(db_path, audit=self.audit)

    def capabilities(self):
        return {
            "service": "quality",
            "version": "phase10",
            "device_modification": "disabled",
            "qa": self.qa.capabilities(),
            "case_intelligence": self.cases.capabilities(),
            "compliance": self.compliance.capabilities(),
            "analytics": self.analytics.capabilities(),
            "audit_chain": self.audit.verify_chain(),
            "privacy_note": export_privacy_note(),
            "redaction_rules": PHASE10_REDACTION_RULES,
            "safety": (
                "Phase 10 performs read-only QA, evidence search, compliance "
                "reporting and analytics. It cannot modify devices."
            ),
        }

    # --------------------------------------------------------------------- QA
    def qa_queue(self, **kwargs):
        return self.qa.eligible_queue(**kwargs)

    def create_review(self, **kwargs):
        return self.qa.create_review(**kwargs)

    def list_reviews(self, **kwargs):
        return self.qa.list_reviews(**kwargs)

    def get_review(self, review_id):
        return self.qa.review_detail(review_id)

    def start_review(self, review_id, **kwargs):
        return self.qa.start_review(review_id, **kwargs)

    def update_checklist_item(self, review_id, item_id, **kwargs):
        return self.qa.update_item(review_id, item_id, **kwargs)

    def signoff(self, review_id, **kwargs):
        return self.qa.signoff(review_id, **kwargs)

    def create_defect(self, review_id, **kwargs):
        return self.qa.create_defect(review_id, **kwargs)

    def list_defects(self, **kwargs):
        return self.qa.list_defects(**kwargs)

    def resolve_defect(self, defect_id, **kwargs):
        return self.qa.resolve_defect(defect_id, **kwargs)

    def reopen(self, review_id, **kwargs):
        return self.qa.reopen(review_id, **kwargs)

    def override(self, review_id, **kwargs):
        return self.qa.override(review_id, **kwargs)

    # -------------------------------------------------------- case intelligence
    def index_case(self, repair_record_id, **kwargs):
        return self.cases.build_index(repair_record_id, **kwargs)

    def search_cases(self, **kwargs):
        return self.cases.search(**kwargs)

    def get_case(self, case_id):
        return self.cases.get_case(case_id)

    def similar_cases(self, case_id, **kwargs):
        return self.cases.similar_cases(case_id, **kwargs)

    def record_feedback(self, case_id, **kwargs):
        return self.cases.record_feedback(case_id, **kwargs)

    # --------------------------------------------------------------- compliance
    def completeness(self, repair_record_id):
        return self.compliance.completeness(repair_record_id)

    def audit_timeline(self, repair_record_id, **kwargs):
        return self.compliance.audit_timeline(repair_record_id, **kwargs)

    def export_package(self, **kwargs):
        return self.compliance.export_package(**kwargs)

    def list_exports(self, **kwargs):
        return self.compliance.list_exports(**kwargs)

    # ---------------------------------------------------------------- analytics
    def metrics(self, **kwargs):
        return self.analytics.metrics(**kwargs)

    def drilldown(self, metric_key, **kwargs):
        return self.analytics.drilldown(metric_key, **kwargs)

    def verify_audit_chain(self):
        return self.audit.verify_chain()

    def qa_report(self, review_id, *, report_format="html", role="qa_lead",
                  actor="local-user"):
        """Generate a redacted HTML/PDF report for a single QA review."""
        from app.core.config import data_dir
        from app.services.quality.reporting import (
            quality_report_filename,
            write_quality_html_report,
            write_quality_pdf_report,
        )

        allowed_roles = {"qa_reviewer", "qa_lead", "compliance"}
        if str(role or "").lower() not in allowed_roles:
            raise PermissionError(
                f"role '{role}' cannot export QA reports; "
                f"allowed roles: {', '.join(sorted(allowed_roles))}"
            )
        detail = self.qa.review_detail(review_id)
        if not detail:
            raise ValueError("QA review was not found")
        review = detail["review"]
        completeness = self.compliance.completeness(review["repair_record_id"])
        indexed = next(
            (row for row in self.cases._rows()
             if row["repair_record_id"] == review["repair_record_id"]),
            None,
        )
        case = self.cases.get_case(indexed["id"]) if indexed else None
        report_format = str(report_format).lower()
        if report_format not in {"html", "pdf"}:
            raise ValueError("report format must be html or pdf")
        context = {
            "title": f"QA report {review['id']}",
            "generated_at": datetime.now(UTC).isoformat(),
            "scope": {"type": "qa_review", "value": str(review["id"])},
            "filters": {},
            "record_counts": {"cases": 1, "checklist_items": len(detail["checklist"])},
            "cases": [{
                "reference": completeness["reference"] if completeness else str(review["repair_record_id"]),
                "repair_record_id": review["repair_record_id"],
                "completeness": completeness["overall"] if completeness else "insufficient_data",
                "qa_status": review["status"],
            }],
            "timeline": (self.compliance.audit_timeline(review["repair_record_id"]) or {}).get("events") or [],
            "qa": detail,
            "similar": case or {},
            "analytics": {"status": "not_included"},
            "manifest": {"algorithm": "sha256", "status": "see export row"},
        }
        target_dir = data_dir() / "quality_reports"
        target_dir.mkdir(parents=True, exist_ok=True)
        path = target_dir / (quality_report_filename("review", review["id"], report_format))
        writer = write_quality_html_report if report_format == "html" else write_quality_pdf_report
        writer(context, path)
        self.audit.record(
            "qa.report_exported", actor=actor, role=role,
            repair_record_id=review["repair_record_id"],
            evidence_ref=f"qa_review:{review['id']}", outcome="completed",
            format=report_format, path=str(path.resolve()),
        )
        return {"format": report_format, "path": str(path.resolve()), "review_id": review["id"]}


__all__ = ["QualityWorkspaceService"]
