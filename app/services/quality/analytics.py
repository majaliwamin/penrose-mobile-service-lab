"""Operational analytics computed strictly from stored Phase 8/9/10 records.

Every response carries its scope, filters and record count. Missing data is
reported as insufficient_data; nothing is inferred or fabricated.
"""

import hashlib
import re
import statistics
from collections import Counter

from app.core.database import get_session
from app.services.diagnostics.redaction import mask_identifier

from .audit import QualityAuditService
from .redaction_service import safe_preview

SUCCESS_STATES = {"completed", "passed", "success", "ok"}
FAILURE_STATES = {"failed", "error", "blocked", "cancelled"}
FINAL_QA_STATES = {"qa_passed", "qa_failed", "qa_conditional", "reopened"}


def _dumps(value):
    import json
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value):
    import json
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _iso(value):
    return value.isoformat() if hasattr(value, "isoformat") else str(value or "")


def _date(value):
    text = _iso(value)
    return text[:10] if text else ""


def _in_range(value, date_from, date_to):
    day = _date(value)
    if not day:
        return True
    if date_from and day < str(date_from):
        return False
    return not (date_to and day > str(date_to))


def _device_digest(value):
    """Accept a raw identifier or a previously displayed masked identifier."""
    if not value:
        return None
    text = str(value)
    displayed = re.search(r"\(id:([0-9a-fA-F]{8})\)", text)
    if displayed:
        return displayed.group(1).lower()
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:8]


class OperationalAnalyticsService:
    """Read-only metrics with explicit scope and insufficient-data states."""

    def __init__(self, db_path=None, audit=None):
        self.db_path = db_path
        self.audit = audit or QualityAuditService(db_path)

    def capabilities(self):
        return {
            "metrics": ["case_volume", "qa_rates", "turnaround", "fault_categories",
                        "frequent_actions", "verification_outcomes", "repeat_indicators",
                        "workflow_actions"],
            "filters": ["date_from", "date_to", "device", "category", "outcome", "qa_status"],
            "rules": [
                "All metrics are computed from stored records at request time.",
                "Scope, filters and record counts are included in every response.",
                "Insufficient data is stated explicitly; missing records are never inferred.",
                "Drill-down is permission-aware and returns redacted case previews.",
            ],
        }

    def _require_drilldown(self, role):
        allowed_roles = {"qa_reviewer", "qa_lead", "compliance"}
        if str(role or "").lower() not in allowed_roles:
            raise PermissionError(
                f"role '{role}' cannot drill down into case records; "
                f"allowed roles: {', '.join(sorted(allowed_roles))}"
            )

    def _source_data(self, date_from=None, date_to=None, device=None, category=None,
                     outcome=None, qa_status=None):
        from app.models.diagnostics import (
            DiagnosticFindingRecord,
            DiagnosticSession,
            RepairRecord,
        )
        from app.models.quality import QADefect, QAReview, QASignoff
        from app.models.repair import (
            RepairPlan,
            RepairStepExecution,
            RepairVerification,
        )

        with get_session(self.db_path) as session:
            records = session.query(RepairRecord).all()
            sessions = session.query(DiagnosticSession).all()
            findings = session.query(DiagnosticFindingRecord).all()
            plans = session.query(RepairPlan).all()
            verifications = session.query(RepairVerification).all()
            reviews = session.query(QAReview).all()
            signoffs = session.query(QASignoff).all()
            defects = session.query(QADefect).all()
            steps = session.query(RepairStepExecution).all()

        sessions_by_record = {}
        for row in sessions:
            if row.repair_record_id:
                sessions_by_record.setdefault(row.repair_record_id, []).append(row)
        findings_by_session = {}
        for row in findings:
            findings_by_session.setdefault(row.session_id, []).append(row)
        plans_by_record = {}
        for row in plans:
            plans_by_record.setdefault(row.repair_record_id, []).append(row)
        verifications_by_record = {}
        for row in verifications:
            verifications_by_record.setdefault(row.repair_record_id, []).append(row)
        reviews_by_record = {}
        for row in reviews:
            reviews_by_record.setdefault(row.repair_record_id, []).append(row)

        def categories_for(record_id):
            result = set()
            for diag in sessions_by_record.get(record_id, []):
                for finding in findings_by_session.get(diag.id, []):
                    if finding.category:
                        result.add(finding.category)
            return sorted(result)

        def outcome_for(record_id):
            rows = verifications_by_record.get(record_id, [])
            if rows:
                return max(rows, key=lambda item: item.created_at or item.id).verdict
            return "not_run"

        def qa_for(record_id):
            rows = reviews_by_record.get(record_id, [])
            if not rows:
                return "not_reviewed"
            return max(rows, key=lambda item: item.created_at or item.id).status

        # Match device filters only through a non-sensitive digest so raw
        # identifiers are never returned or compared in the clear.
        device_digest = _device_digest(device)
        selected = []
        for record in records:
            cats = categories_for(record.id)
            masked_device = (
                mask_identifier(record.device_identifier) if record.device_identifier else "unidentified"
            )
            if not _in_range(record.created_at, date_from, date_to):
                continue
            if device_digest and device_digest not in masked_device:
                continue
            if category and category.lower() not in {item.lower() for item in cats}:
                continue
            if outcome and outcome != outcome_for(record.id):
                continue
            if qa_status and qa_status != qa_for(record.id):
                continue
            selected.append(record)

        selected_ids = {row.id for row in selected}
        return {
            "records": selected,
            "sessions": [row for row in sessions if row.repair_record_id in selected_ids],
            "findings": [
                row for row in findings
                if any(item.id == row.session_id for item in sessions if item.repair_record_id in selected_ids)
            ],
            "plans": [row for row in plans if row.repair_record_id in selected_ids],
            "verifications": [row for row in verifications if row.repair_record_id in selected_ids],
            "reviews": [row for row in reviews if row.repair_record_id in selected_ids],
            "signoffs": [row for row in signoffs if row.repair_record_id in selected_ids],
            "defects": [row for row in defects if row.repair_record_id in selected_ids],
            "steps": [
                row for row in steps
                if any(plan.id == row.plan_id for plan in plans if plan.repair_record_id in selected_ids)
            ],
            "sessions_by_record": {key: value for key, value in sessions_by_record.items() if key in selected_ids},
            "findings_by_session": findings_by_session,
            "verifications_by_record": {key: value for key, value in verifications_by_record.items() if key in selected_ids},
            "reviews_by_record": {key: value for key, value in reviews_by_record.items() if key in selected_ids},
        }

    def metrics(self, *, date_from=None, date_to=None, device=None, category=None,
                outcome=None, qa_status=None):
        if date_from and date_to and str(date_from) > str(date_to):
            raise ValueError("date_from must not be after date_to")
        data = self._source_data(date_from, date_to, device, category, outcome, qa_status)
        records = data["records"]
        filters = {
            key: value for key, value in {
                "date_from": date_from, "date_to": date_to, "device": device,
                "category": category, "outcome": outcome, "qa_status": qa_status,
            }.items() if value
        }
        scope = {
            "source": "repair_records + diagnostic_sessions/findings + repair_plans/steps/verifications + qa_reviews/signoffs/defects",
            "filters": filters,
            "record_count": len(records),
            "date_range": {"from": date_from, "to": date_to},
        }

        by_period = Counter(_date(row.created_at) or "unknown" for row in records)
        by_device = Counter(
            mask_identifier(row.device_identifier) if row.device_identifier else "unidentified"
            for row in records
        )

        def categories_for(record_id):
            result = set()
            for diag in data["sessions_by_record"].get(record_id, []):
                for finding in data["findings_by_session"].get(diag.id, []):
                    if finding.category:
                        result.add(finding.category)
            return sorted(result)

        by_category = Counter()
        by_outcome = Counter()
        for row in records:
            cats = categories_for(row.id)
            for item in cats:
                by_category[item] += 1
            if not cats:
                by_category["unspecified"] += 1
            verdicts = data["verifications_by_record"].get(row.id, [])
            by_outcome[verdicts[0].verdict if verdicts else "not_run"] += 1

        review_states = Counter(row.status for row in data["reviews"])
        denominator = sum(review_states[item] for item in FINAL_QA_STATES)
        qa_rates = {
            key: {
                "count": review_states[key],
                "percent": round(100.0 * review_states[key] / denominator, 1) if denominator else None,
            }
            for key in ("qa_passed", "qa_failed", "qa_conditional", "reopened")
        }
        qa_rates.update({
            "denominator": denominator,
            "status": "ok" if denominator else "insufficient_data",
            "message": None if denominator else "No final QA review states are stored for this scope.",
        })

        hours = []
        for review in data["reviews"]:
            if review.created_at and review.completed_at:
                hours.append((review.completed_at - review.created_at).total_seconds() / 3600)
        turnaround_source = "qa_review.created_at -> qa_review.completed_at"
        if not hours:
            for verification in data["verifications"]:
                record = next((item for item in records if item.id == verification.repair_record_id), None)
                if record and record.created_at and verification.created_at:
                    hours.append((verification.created_at - record.created_at).total_seconds() / 3600)
            turnaround_source = "repair_record.created_at -> repair_verification.created_at"
        turnaround = {
            "average_hours": round(statistics.mean(hours), 2) if hours else None,
            "median_hours": round(statistics.median(hours), 2) if hours else None,
            "record_count": len(hours),
            "source": turnaround_source,
            "status": "ok" if hours else "insufficient_data",
            "message": None if hours else "No comparable timestamps exist; turnaround is unavailable.",
        }

        fault_categories = Counter(
            finding.category or "unspecified" for finding in data["findings"]
        )
        actions = Counter()
        for plan in data["plans"]:
            for item in (_loads(plan.actions_json) or []):
                name = item.get("operation_id") or item.get("action")
                if name:
                    actions[str(name)] += 1
        verification_outcomes = Counter(row.verdict for row in data["verifications"])

        device_groups = {}
        for row in records:
            if not row.device_identifier:
                continue
            digest = hashlib.sha256(str(row.device_identifier).encode("utf-8")).hexdigest()
            device_groups.setdefault(digest, []).append(row)
        repeat_devices = [
            {
                "device": mask_identifier(rows[0].device_identifier),
                "case_count": len(rows),
                "case_ids": [item.id for item in rows],
            }
            for digest, rows in device_groups.items() if len(rows) > 1
        ]
        repeat_indicators = {
            "reopened_reviews": review_states["reopened"],
            "open_or_resolved_defects": len(data["defects"]),
            "repeat_devices": repeat_devices[:20],
            "status": "ok" if records else "insufficient_data",
            "message": None if records else "No case records are available in this scope.",
        }

        step_states = Counter(str(row.status).lower() for row in data["steps"])
        success = sum(step_states[item] for item in SUCCESS_STATES)
        failure = sum(step_states[item] for item in FAILURE_STATES)
        total = len(data["steps"])
        workflow_actions = {
            "success": success,
            "failure": failure,
            "other": total - success - failure,
            "success_rate_percent": round(100.0 * success / total, 1) if total else None,
            "failure_rate_percent": round(100.0 * failure / total, 1) if total else None,
            "record_count": total,
            "status": "ok" if total else "insufficient_data",
            "message": None if total else "No recorded step executions are available in this scope.",
        }

        return {
            "status": "ok" if records else "insufficient_data",
            "scope": scope,
            "case_volume": {
                "total": len(records),
                "by_period": dict(sorted(by_period.items())),
                "by_device": dict(by_device.most_common(20)),
                "by_category": dict(by_category.most_common(20)),
                "by_outcome": dict(by_outcome.most_common()),
            },
            "qa_rates": qa_rates,
            "turnaround": turnaround,
            "fault_categories": dict(fault_categories.most_common(20)),
            "frequent_actions": dict(actions.most_common(20)),
            "verification_outcomes": dict(verification_outcomes.most_common()),
            "repeat_indicators": repeat_indicators,
            "workflow_actions": workflow_actions,
            "message": None if records else "No repair records match the current filters.",
        }

    def drilldown(self, metric_key, *, role="qa_lead", limit=25, **filters):
        self._require_drilldown(role)
        data = self._source_data(
            filters.get("date_from"), filters.get("date_to"), filters.get("device"),
            filters.get("category"), filters.get("outcome"), filters.get("qa_status"),
        )
        records = data["records"]
        selected = {row.id for row in records}
        if metric_key == "qa_rates":
            selected = {row.repair_record_id for row in data["reviews"]}
        elif metric_key == "fault_categories":
            session_ids = {row.id for row in data["sessions"]}
            selected = {
                row.repair_record_id for row in data["sessions"]
                if any(item.session_id in session_ids and item.category == filters.get("value")
                       for item in data["findings"])
            }
        elif metric_key == "frequent_actions":
            selected = {
                row.repair_record_id for row in data["plans"]
                if any(
                    str(item.get("operation_id") or item.get("action")) == filters.get("value")
                    for item in (_loads(row.actions_json) or [])
                )
            }
        elif metric_key == "verification_outcomes":
            selected = {
                row.repair_record_id for row in data["verifications"]
                if filters.get("value") is None or row.verdict == filters.get("value")
            }
        elif metric_key == "workflow_actions":
            selected = {
                plan.repair_record_id
                for plan in data["plans"]
                if any(step.plan_id == plan.id for step in data["steps"])
            }
        elif metric_key == "repeat_indicators":
            counts = {}
            for row in records:
                if row.device_identifier:
                    digest = hashlib.sha256(str(row.device_identifier).encode("utf-8")).hexdigest()
                    counts.setdefault(digest, []).append(row.id)
            repeated = {item for ids in counts.values() if len(ids) > 1 for item in ids}
            reopened = {row.repair_record_id for row in data["reviews"] if row.status == "reopened"}
            selected = repeated | reopened
        elif metric_key not in {"case_volume", "turnaround"}:
            raise ValueError(f"unknown metric_key: {metric_key}")

        cases = []
        for row in records:
            if row.id not in selected:
                continue
            cases.append(safe_preview({
                "repair_record_id": row.id,
                "reference": row.reference,
                "device": mask_identifier(row.device_identifier) if row.device_identifier else None,
                "status": row.status,
                "created_at": _iso(row.created_at),
            }))
            if len(cases) >= int(limit):
                break
        return {
            "status": "ok" if cases else "no_matching_cases",
            "scope": {"metric_key": metric_key, "filters": filters, "record_count": len(cases)},
            "cases": cases,
            "message": None if cases else "No underlying case records are available for this metric.",
        }


__all__ = ["OperationalAnalyticsService"]
