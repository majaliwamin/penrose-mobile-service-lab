"""Evidence-driven QA workflow: queue, checklists, signoff, defects and overrides.

Every state change is permission-aware and appended to the Phase 10 hash-chained
audit log. Notes and reasons are redacted before persistence; no device command
is ever invoked by this module.
"""

import hashlib
import json

from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import mask_identifier

from .audit import QualityAuditService
from .redaction_service import safe_text

QA_STATUSES = (
    "pending_qa", "in_review", "qa_passed", "qa_failed", "qa_conditional", "reopened",
)
ITEM_STATUSES = ("pass", "fail", "n/a", "needs_review")
SEVERITIES = ("low", "medium", "high", "critical")

VALID_TRANSITIONS = {
    "pending_qa": {"in_review", "qa_failed", "qa_conditional"},
    "in_review": {"qa_passed", "qa_failed", "qa_conditional", "reopened"},
    "qa_passed": {"reopened"},
    "qa_failed": {"reopened", "in_review"},
    "qa_conditional": {"reopened", "in_review", "qa_passed"},
    "reopened": {"in_review", "qa_passed", "qa_failed", "qa_conditional"},
}

ROLE_PERMISSIONS = {
    "technician": {"review", "feedback"},
    "qa_reviewer": {"review", "signoff", "defect", "reopen", "feedback"},
    "qa_lead": {"review", "signoff", "defect", "reopen", "override", "feedback", "compliance"},
    "compliance": {"compliance"},
}

CHECKLIST_TEMPLATES = {
    "general": [
        ("identity_verified", "Device identity verified from stored diagnostic evidence", "identity"),
        ("diagnostic_linked", "Phase 8 diagnostic session is complete and linked to the case", "diagnostics"),
        ("authorization_recorded", "Owner authorization and policy assertions are recorded", "policy"),
        ("preflight_passed", "Phase 9 preflight passed with no blockers", "repair"),
        ("actions_traceable", "Executed actions match the confirmed repair plan", "repair"),
        ("verification_recorded", "Post-repair verification result is recorded", "verification"),
        ("no_bypass", "No bootloader, FRP, MDM, ownership or protection bypass was used", "policy"),
        ("privacy_redacted", "Evidence and report contain no unredacted personal data", "privacy"),
    ],
    "firmware_flash": [
        ("firmware_integrity", "Firmware SHA-256 matches the repository record", "firmware"),
        ("firmware_compatibility", "Firmware compatibility decision is recorded", "firmware"),
        ("partition_evidence", "Target partition evidence is recorded", "firmware"),
    ],
    "boot_recovery": [
        ("boot_state_verified", "Bootloader and FRP state verified without bypass", "policy"),
        ("recovery_path_documented", "Recovery path documented in technician notes", "repair"),
    ],
}


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _actor(value, default="local-technician"):
    return safe_text(value or default, 80) or default


def _template_for_actions(actions):
    names = {str(item.get("operation_id") or item.get("action") or "") for item in (actions or [])}
    if names & {"firmware.flash_partition", "firmware.sideload"}:
        return "firmware_flash"
    if "device.reboot_bootloader" in names:
        return "boot_recovery"
    return "general"


def _items_for_template(template):
    items = list(CHECKLIST_TEMPLATES.get(template) or CHECKLIST_TEMPLATES["general"])
    for extra in CHECKLIST_TEMPLATES["firmware_flash"], CHECKLIST_TEMPLATES["boot_recovery"]:
        if template == "general":
            continue
        if extra is CHECKLIST_TEMPLATES.get(template):
            items.extend(extra)
    return items


class QAWorkflowService:
    """QA queue, checklist execution and auditable state transitions."""

    def __init__(self, db_path=None, audit=None, diagnostics=None, repair=None):
        self.db_path = db_path
        self.audit = audit or QualityAuditService(db_path)
        self.diagnostics = diagnostics
        self.repair = repair

    # ------------------------------------------------------------- capabilities
    def capabilities(self):
        return {
            "statuses": list(QA_STATUSES),
            "transitions": {key: sorted(value) for key, value in VALID_TRANSITIONS.items()},
            "item_statuses": list(ITEM_STATUSES),
            "severities": list(SEVERITIES),
            "templates": {
                key: [{"key": item[0], "prompt": item[1], "category": item[2]} for item in value]
                for key, value in CHECKLIST_TEMPLATES.items()
            },
            "roles": {key: sorted(value) for key, value in ROLE_PERMISSIONS.items()},
            "rules": [
                "QA is evidence-based; pass items require an evidence reference.",
                "Failed or conditional signoff requires a defect/reopen record.",
                "Overrides require qa_lead role, justification and an audit entry.",
                "No device-modifying command is invoked by Phase 10.",
            ],
        }

    def _require(self, role, permission):
        allowed = ROLE_PERMISSIONS.get(str(role or "").lower(), set())
        if permission not in allowed:
            raise PermissionError(
                f"role '{role}' is not permitted to {permission}; "
                f"allowed roles: {', '.join(sorted(key for key, value in ROLE_PERMISSIONS.items() if permission in value))}"
            )

    def _record(self, action, review, actor, role, outcome, evidence_ref=None, **details):
        return self.audit.record(
            action,
            actor=actor,
            role=role,
            repair_record_id=review.get("repair_record_id") if isinstance(review, dict) else review.repair_record_id,
            evidence_ref=evidence_ref or f"qa_review:{review['id'] if isinstance(review, dict) else review.id}",
            outcome=outcome,
            **details,
        )

    # -------------------------------------------------------------------- queue
    def eligible_queue(self, limit=50, include_completed=False):
        from app.models.diagnostics import RepairRecord
        from app.models.quality import QAReview
        from app.models.repair import RepairPlan, RepairVerification

        with get_session(self.db_path) as session:
            records = session.query(RepairRecord).order_by(RepairRecord.created_at.desc()).limit(limit * 4).all()
            reviews = session.query(QAReview).all()
            plans = session.query(RepairPlan).all()
            verifications = session.query(RepairVerification).all()
        reviews_by_record = {}
        for row in reviews:
            reviews_by_record.setdefault(row.repair_record_id, []).append(row)
        plans_by_record = {}
        for row in plans:
            plans_by_record.setdefault(row.repair_record_id, []).append(row)
        verifications_by_record = {}
        for row in verifications:
            verifications_by_record.setdefault(row.repair_record_id, []).append(row)

        result = []
        for record in records:
            verification = max(
                verifications_by_record.get(record.id, []),
                key=lambda item: item.created_at or item.id,
                default=None,
            )
            plan = max(
                plans_by_record.get(record.id, []),
                key=lambda item: item.created_at or item.id,
                default=None,
            )
            existing = reviews_by_record.get(record.id, [])
            latest_review = max(existing, key=lambda item: item.created_at or item.id, default=None)
            ready_state = str(record.status or "").lower() in {"ready_for_qa", "ready", "ready_for_review"}
            eligible = verification is not None or ready_state
            if not eligible:
                continue
            if not include_completed and latest_review and latest_review.status in {"qa_passed", "qa_conditional"}:
                continue
            result.append({
                "repair_record_id": record.id,
                "reference": record.reference,
                "device": mask_identifier(record.device_identifier) if record.device_identifier else None,
                "record_status": record.status,
                "plan_id": plan.id if plan else None,
                "verification_id": verification.id if verification else None,
                "verification_verdict": verification.verdict if verification else None,
                "qa_status": latest_review.status if latest_review else "not_reviewed",
                "qa_review_id": latest_review.id if latest_review else None,
                "eligibility_reason": (
                    "post-repair verification recorded" if verification else "technician marked ready"
                ),
            })
            if len(result) >= limit:
                break
        return {
            "status": "ok" if result else "no_eligible_cases",
            "count": len(result),
            "cases": result,
            "message": None if result else "No repair cases are eligible for QA from stored records.",
        }

    # ------------------------------------------------------------------ reviews
    def _get_review(self, review_id):
        from app.models.quality import QAReview

        with get_session(self.db_path) as session:
            row = session.get(QAReview, int(review_id))
            return row.to_dict() if row else None

    def get_review(self, review_id):
        return self._get_review(review_id)

    def list_reviews(self, repair_record_id=None, status=None, limit=50):
        from app.models.quality import QAReview

        with get_session(self.db_path) as session:
            query = session.query(QAReview)
            if repair_record_id is not None:
                query = query.filter_by(repair_record_id=int(repair_record_id))
            if status:
                query = query.filter_by(status=status)
            rows = query.order_by(QAReview.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def create_review(self, repair_record_id, *, actor="local-technician", role="technician",
                      plan_id=None, verification_id=None, notes=None, manual_selection=False):
        from app.models.diagnostics import RepairRecord
        from app.models.quality import QAChecklistItem, QAReview
        from app.models.repair import RepairPlan, RepairVerification

        self._require(role, "review")
        actor = _actor(actor)
        repair_record_id = int(repair_record_id)
        with session_scope(self.db_path) as session:
            record = session.get(RepairRecord, repair_record_id)
            if record is None:
                raise ValueError("repair record was not found")
            plan = session.get(RepairPlan, int(plan_id)) if plan_id else None
            if plan and plan.repair_record_id != repair_record_id:
                raise ValueError("plan does not belong to the selected repair record")
            verification = (
                session.get(RepairVerification, int(verification_id)) if verification_id else None
            )
            if verification and verification.repair_record_id != repair_record_id:
                raise ValueError("verification does not belong to the selected repair record")
            actions = _loads(plan.actions_json) if plan else []
            template = _template_for_actions(actions)
            existing = (
                session.query(QAReview)
                .filter_by(repair_record_id=repair_record_id, status="pending_qa")
                .first()
            )
            if existing and not manual_selection:
                raise ValueError("a pending QA review already exists for this repair record")
            row = QAReview(
                repair_record_id=repair_record_id,
                plan_id=plan.id if plan else None,
                verification_id=verification.id if verification else None,
                actor=actor,
                status="pending_qa",
                checklist_template=template,
                evidence_json=_dumps({
                    "plan_id": plan.id if plan else None,
                    "verification_id": verification.id if verification else None,
                    "verdict": verification.verdict if verification else None,
                }),
                reason_redacted=safe_text(notes) or None,
                manual_selection=bool(manual_selection),
            )
            session.add(row)
            session.flush()
            for key, prompt, category in _items_for_template(template):
                session.add(QAChecklistItem(
                    review_id=row.id, key=key, prompt=prompt, category=category,
                    status="needs_review", required=True,
                ))
            result = row.to_dict()
        self._record("qa.review_created", result, actor, role, "pending_qa",
                     template=template, manual_selection=bool(manual_selection))
        return result

    def review_detail(self, review_id):
        from app.models.quality import QAChecklistItem, QADefect, QAOverride, QASignoff

        review = self._get_review(review_id)
        if review is None:
            return None
        with get_session(self.db_path) as session:
            items = (
                session.query(QAChecklistItem).filter_by(review_id=review["id"])
                .order_by(QAChecklistItem.id).all()
            )
            signoffs = (
                session.query(QASignoff).filter_by(review_id=review["id"])
                .order_by(QASignoff.created_at).all()
            )
            defects = (
                session.query(QADefect).filter_by(review_id=review["id"])
                .order_by(QADefect.created_at).all()
            )
            overrides = (
                session.query(QAOverride).filter_by(review_id=review["id"])
                .order_by(QAOverride.created_at).all()
            )
        return {
            "review": review,
            "checklist": [row.to_dict() for row in items],
            "checklist_status": self.checklist_status(review["id"]),
            "signoffs": [row.to_dict() for row in signoffs],
            "defects": [row.to_dict() for row in defects],
            "overrides": [row.to_dict() for row in overrides],
            "evidence": self.review_evidence(review["id"]),
        }

    def review_evidence(self, review_id):
        """Return redacted Phase 8/9 evidence linked to a QA review."""
        review = self._get_review(review_id)
        if review is None:
            return None
        evidence = dict(review.get("evidence") or {})
        if self.repair is not None:
            if review.get("plan_id") and evidence.get("plan") is None:
                detail = self.repair.plan_detail(review["plan_id"]) or {}
                evidence["plan"] = detail.get("plan") or {}
                evidence["preflight"] = (detail.get("preflights") or [{}])[0]
                evidence["confirmations"] = detail.get("confirmations") or []
                evidence["steps"] = detail.get("steps") or []
                evidence["rollbacks"] = detail.get("rollbacks") or []
            if review.get("verification_id") and evidence.get("verification") is None:
                evidence["verification"] = self.repair.get_verification(review["verification_id"]) or {}
        if self.diagnostics is not None and evidence.get("plan"):
            session_id = evidence["plan"].get("diagnostic_session_id")
            if session_id:
                session_data = self.diagnostics.get_session(int(session_id)) or {}
                evidence["diagnostic_session"] = {
                    "id": session_id,
                    "created_at": session_data.get("created_at"),
                    "status": session_data.get("db_status") or session_data.get("status"),
                    "findings": [
                        {
                            "finding_id": item.get("finding_id"),
                            "category": item.get("category"),
                            "severity": item.get("severity"),
                            "title": item.get("title"),
                        }
                        for item in session_data.get("findings") or []
                    ],
                    "observations": [
                        {"kind": item.get("kind"), "text": item.get("text")}
                        for item in session_data.get("observations") or []
                    ],
                }
        return evidence

    # ---------------------------------------------------------------- checklist
    def checklist_status(self, review_id):
        from app.models.quality import QAChecklistItem

        with get_session(self.db_path) as session:
            items = (
                session.query(QAChecklistItem).filter_by(review_id=int(review_id)).all()
            )
            data = [row.to_dict() for row in items]
        counts = {key: 0 for key in ITEM_STATUSES}
        for item in data:
            counts[item["status"]] = counts.get(item["status"], 0) + 1
        missing = []
        for item in data:
            if not item["required"]:
                continue
            if item["status"] == "needs_review":
                missing.append({"item_id": item["id"], "key": item["key"], "reason": "not reviewed"})
            elif item["status"] == "pass" and not item["evidence_ref"]:
                missing.append({"item_id": item["id"], "key": item["key"], "reason": "pass without evidence reference"})
            elif item["status"] == "fail" and not (item["notes"] or item["evidence_ref"]):
                missing.append({"item_id": item["id"], "key": item["key"], "reason": "fail without explanation"})
        scored = counts["pass"] + counts["fail"] + counts["n/a"]
        score = round(100.0 * counts["pass"] / scored, 1) if scored else None
        return {
            "status": "ready" if data and not missing else ("incomplete" if data else "no_checklist"),
            "ready": bool(data) and not missing,
            "record_count": len(data),
            "counts": counts,
            "score_percent": score,
            "missing": missing,
            "message": (
                None if not missing else "Required checklist evidence is incomplete."
            ),
        }

    def update_item(self, review_id, item_id, *, status, evidence_ref=None, notes=None,
                    actor="local-technician", role="qa_reviewer"):
        from app.models.quality import QAChecklistItem

        self._require(role, "review")
        if status not in ITEM_STATUSES:
            raise ValueError(f"status must be one of {', '.join(ITEM_STATUSES)}")
        actor = _actor(actor)
        evidence_ref = safe_text(evidence_ref, 255) if evidence_ref else None
        notes = safe_text(notes) if notes else None
        if status == "pass" and not evidence_ref:
            raise ValueError("a pass item requires an evidence reference")
        with session_scope(self.db_path) as session:
            item = session.get(QAChecklistItem, int(item_id))
            if item is None or item.review_id != int(review_id):
                raise ValueError("checklist item was not found for this review")
            item.status = status
            item.evidence_ref = evidence_ref
            item.notes_redacted = notes
            item.actor = actor
            session.flush()
            result = item.to_dict()
        self._record("qa.item_updated", {"id": int(review_id), "repair_record_id": self._record_id(review_id)},
                     actor, role, status, evidence_ref=evidence_ref,
                     item_id=result["id"], item_key=result["key"])
        return result

    def _record_id(self, review_id):
        review = self._get_review(int(review_id))
        return review["repair_record_id"] if review else None

    def start_review(self, review_id, *, actor="local-technician", role="qa_reviewer"):
        from app.models.quality import QAReview

        self._require(role, "review")
        actor = _actor(actor)
        with session_scope(self.db_path) as session:
            row = session.get(QAReview, int(review_id))
            if row is None:
                raise ValueError("QA review was not found")
            if row.status != "pending_qa":
                raise ValueError(f"cannot start review from status {row.status}")
            row.status = "in_review"
            row.actor = actor
            session.flush()
            result = row.to_dict()
        self._record("qa.review_started", result, actor, role, "in_review")
        return result

    # ----------------------------------------------------------------- signoff
    def signoff(self, review_id, *, decision, justification=None, evidence_ref=None,
                actor="local-technician", role="qa_reviewer", defect=None):
        from app.models.quality import QADefect, QAReview, QASignoff

        self._require(role, "signoff")
        if decision not in {"qa_passed", "qa_failed", "qa_conditional"}:
            raise ValueError("decision must be qa_passed, qa_failed or qa_conditional")
        review = self._get_review(review_id)
        if review is None:
            raise ValueError("QA review was not found")
        if review["status"] not in VALID_TRANSITIONS:
            raise ValueError(f"unknown review status {review['status']}")
        if decision not in VALID_TRANSITIONS[review["status"]]:
            raise ValueError(
                f"transition {review['status']} -> {decision} is not permitted; use override with qa_lead role"
            )
        checklist = self.checklist_status(review_id)
        if decision == "qa_passed" and not checklist["ready"]:
            raise ValueError(
                "cannot pass QA while required checklist evidence is incomplete; "
                "use an explicit override with qa_lead role"
            )
        if decision in {"qa_failed", "qa_conditional"}:
            if not defect or not all(defect.get(key) for key in ("reason", "severity", "corrective_action")):
                raise ValueError("failed or conditional QA requires reason, severity and corrective_action")
            if defect["severity"] not in SEVERITIES:
                raise ValueError(f"severity must be one of {', '.join(SEVERITIES)}")
        justification = safe_text(justification) or None
        evidence_ref = safe_text(evidence_ref, 255) or None
        actor = _actor(actor)
        digest_source = {
            "review_id": review["id"],
            "repair_record_id": review["repair_record_id"],
            "decision": decision,
            "checklist": checklist["counts"],
            "actor": actor,
            "justification": justification,
            "evidence_ref": evidence_ref,
        }
        digest = hashlib.sha256(_dumps(digest_source).encode("utf-8")).hexdigest()
        with session_scope(self.db_path) as session:
            signoff = QASignoff(
                review_id=review["id"], repair_record_id=review["repair_record_id"],
                actor=actor, role=role, decision=decision,
                justification_redacted=justification, evidence_ref=evidence_ref, digest=digest,
            )
            session.add(signoff)
            if defect:
                session.add(QADefect(
                    review_id=review["id"], repair_record_id=review["repair_record_id"],
                    actor=actor, severity=defect["severity"],
                    reason_redacted=safe_text(defect["reason"]),
                    corrective_action_redacted=safe_text(defect["corrective_action"]),
                    evidence_ref=safe_text(defect.get("evidence_ref") or evidence_ref, 255),
                    status="open",
                ))
            row = session.get(QAReview, review["id"])
            row.status = decision
            row.actor = actor
            row.reason_redacted = justification
            from datetime import UTC, datetime
            row.completed_at = datetime.now(UTC)
            session.flush()
            result = row.to_dict()
            signoff_data = signoff.to_dict()
        self._record(
            "qa.signoff_recorded", result, actor, role, decision,
            evidence_ref=evidence_ref or f"qa_signoff:{signoff_data['id']}",
            digest=digest, defect_created=bool(defect),
        )
        return {"review": result, "signoff": signoff_data, "checklist": checklist}

    # ------------------------------------------------------------------ defects
    def create_defect(self, review_id, *, reason, severity, corrective_action,
                      evidence_ref=None, actor="local-technician", role="qa_reviewer"):
        from app.models.quality import QADefect

        self._require(role, "defect")
        if severity not in SEVERITIES:
            raise ValueError(f"severity must be one of {', '.join(SEVERITIES)}")
        review = self._get_review(review_id)
        if review is None:
            raise ValueError("QA review was not found")
        actor = _actor(actor)
        with session_scope(self.db_path) as session:
            row = QADefect(
                review_id=review["id"], repair_record_id=review["repair_record_id"],
                actor=actor, severity=severity,
                reason_redacted=safe_text(reason) or "",
                corrective_action_redacted=safe_text(corrective_action) or "",
                evidence_ref=safe_text(evidence_ref, 255) if evidence_ref else None,
                status="open",
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._record("qa.defect_created", review, actor, role, "open",
                     evidence_ref=result["evidence_ref"], defect_id=result["id"], severity=severity)
        return result

    def list_defects(self, repair_record_id=None, status=None, limit=50):
        from app.models.quality import QADefect

        with get_session(self.db_path) as session:
            query = session.query(QADefect)
            if repair_record_id is not None:
                query = query.filter_by(repair_record_id=int(repair_record_id))
            if status:
                query = query.filter_by(status=status)
            rows = query.order_by(QADefect.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def resolve_defect(self, defect_id, *, actor="local-technician", role="qa_reviewer", note=None):
        from app.models.quality import QADefect

        self._require(role, "defect")
        actor = _actor(actor)
        with session_scope(self.db_path) as session:
            row = session.get(QADefect, int(defect_id))
            if row is None:
                raise ValueError("defect was not found")
            from datetime import UTC, datetime
            row.status = "resolved"
            row.resolved_at = datetime.now(UTC)
            session.flush()
            result = row.to_dict()
        self.audit.record(
            "qa.defect_resolved", actor=actor, role=role,
            repair_record_id=result["repair_record_id"],
            evidence_ref=f"qa_defect:{result['id']}", outcome="resolved", note=note,
        )
        return result

    def reopen(self, review_id, *, reason, severity, corrective_action,
               evidence_ref=None, actor="local-technician", role="qa_reviewer"):
        from app.models.quality import QAReview

        self._require(role, "reopen")
        review = self._get_review(review_id)
        if review is None:
            raise ValueError("QA review was not found")
        if review["status"] not in {"qa_passed", "qa_failed", "qa_conditional", "in_review", "reopened"}:
            raise ValueError(f"cannot reopen from status {review['status']}")
        actor = _actor(actor)
        defect = self.create_defect(
            review_id, reason=reason, severity=severity,
            corrective_action=corrective_action, evidence_ref=evidence_ref,
            actor=actor, role=role,
        )
        with session_scope(self.db_path) as session:
            row = session.get(QAReview, review["id"])
            row.status = "reopened"
            row.completed_at = None
            row.actor = actor
            row.reason_redacted = safe_text(reason)
            session.flush()
            result = row.to_dict()
        self._record("qa.reopened", result, actor, role, "reopened",
                     evidence_ref=defect["evidence_ref"], defect_id=defect["id"])
        return {"review": result, "defect": defect}

    # ----------------------------------------------------------------- overrides
    def override(self, review_id, *, new_status, justification, evidence_ref=None,
                 actor="local-user", role="qa_lead"):
        from app.models.quality import QAOverride, QAReview

        self._require(role, "override")
        if new_status not in QA_STATUSES:
            raise ValueError(f"new_status must be one of {', '.join(QA_STATUSES)}")
        justification = safe_text(justification)
        if not justification or not justification.strip():
            raise ValueError("an explicit justification is required for an override")
        justification = justification.strip()
        review = self._get_review(review_id)
        if review is None:
            raise ValueError("QA review was not found")
        actor = _actor(actor)
        with session_scope(self.db_path) as session:
            row = QAOverride(
                review_id=review["id"], repair_record_id=review["repair_record_id"],
                actor=actor, role=role, previous_status=review["status"],
                new_status=new_status, justification_redacted=justification,
                evidence_ref=safe_text(evidence_ref, 255) if evidence_ref else None,
            )
            session.add(row)
            review_row = session.get(QAReview, review["id"])
            review_row.status = new_status
            review_row.actor = actor
            review_row.reason_redacted = justification
            if new_status in {"qa_passed", "qa_failed", "qa_conditional"}:
                from datetime import UTC, datetime
                review_row.completed_at = datetime.now(UTC)
            session.flush()
            result = review_row.to_dict()
            override_data = row.to_dict()
        self._record(
            "qa.override_recorded", result, actor, role, new_status,
            evidence_ref=override_data["evidence_ref"] or f"qa_override:{override_data['id']}",
            previous_status=review["status"], justification=justification,
        )
        return {"review": result, "override": override_data}


__all__ = ["CHECKLIST_TEMPLATES", "QA_STATUSES", "VALID_TRANSITIONS", "QAWorkflowService"]
