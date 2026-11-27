"""Evidence-linked historical case search and transparent similarity scoring.

This is a search engine over stored QA/compliance records, not a diagnostic
assistant. Suggestions are labelled as historical patterns, include match
reasons and source case IDs, and are suppressed when evidence is insufficient.
No device command is invoked by this module.
"""

import hashlib
import json
import re
from datetime import UTC, datetime

from app.core.database import get_session, session_scope
from app.services.diagnostics.redaction import redact_text

from .audit import QualityAuditService
from .redaction_service import safe_preview, safe_text

SUGGESTION_LABEL = (
    "Historical pattern / similar case for review only — not a confirmed "
    "diagnosis, root cause or guaranteed fix."
)
MIN_SIMILARITY = 25.0
FEEDBACK_RATINGS = ("helpful", "not_helpful", "relevant")

TOKEN_RE = re.compile(r"[a-z0-9_.-]{3,}")

SIMILARITY_RUBRIC = {
    "exact_device": 35.0,
    "same_model": 20.0,
    "same_manufacturer": 8.0,
    "same_category": 15.0,
    "finding_overlap_max": 20.0,
    "symptom_overlap_max": 15.0,
    "action_overlap_max": 10.0,
    "same_verification_outcome": 5.0,
    "same_qa_outcome": 5.0,
    "feedback_bonus_per_rating": 3.0,
    "feedback_bonus_cap": 6.0,
    "minimum_score": MIN_SIMILARITY,
    "note": (
        "Weights sum to a 0-100 score. Overlap is Jaccard similarity of "
        "redacted token sets. Only stored evidence fields are compared."
    ),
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


def _tokens(values):
    result = set()
    for value in values or []:
        for token in TOKEN_RE.findall(str(value).lower()):
            if token not in {"the", "and", "for", "with", "none", "unknown", "not", "run"}:
                result.add(token)
    return result


def _jaccard(left, right):
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def _actor(value, default="local-technician"):
    return safe_text(value or default, 80) or default


_PLACEHOLDER_EVIDENCE = {"unspecified", "not_run", "not_reviewed", "unknown", "none"}


def _has_evidence(value):
    """Return True only for a non-placeholder indexed evidence value."""
    if value in (None, "", [], {}):
        return False
    return not (isinstance(value, str) and value.strip().lower() in _PLACEHOLDER_EVIDENCE)


class CaseIntelligenceService:
    """Index, search and compare evidence-linked repair cases."""

    def __init__(self, db_path=None, audit=None, diagnostics=None, repair=None):
        self.db_path = db_path
        self.audit = audit or QualityAuditService(db_path)
        self.diagnostics = diagnostics
        self.repair = repair

    def capabilities(self):
        return {
            "label": SUGGESTION_LABEL,
            "rubric": SIMILARITY_RUBRIC,
            "filters": ["device", "category", "symptom", "finding", "action", "outcome",
                        "qa_status", "date_from", "date_to"],
            "ratings": list(FEEDBACK_RATINGS),
            "rules": [
                "Only stored repair records, diagnostics, workflows and QA outcomes are indexed.",
                "Case previews are redacted and use masked identifiers.",
                "Suggestions below the documented threshold are not shown.",
            ],
        }

    # ------------------------------------------------------------------ indexing
    def build_index(self, repair_record_id, *, actor="local-technician", role="technician"):
        from app.models.diagnostics import (
            DiagnosticFindingRecord,
            DiagnosticResult,
            DiagnosticSession,
            RepairRecord,
            TechnicianObservation,
        )
        from app.models.quality import CaseIndex, QAReview, QASignoff
        from app.models.repair import (
            RepairPlan,
            RepairStepExecution,
            RepairVerification,
        )

        self._require_feedback_role(role)
        actor = _actor(actor)
        repair_record_id = int(repair_record_id)
        with session_scope(self.db_path) as session:
            record = session.get(RepairRecord, repair_record_id)
            if record is None:
                raise ValueError("repair record was not found")
            plans = (
                session.query(RepairPlan).filter_by(repair_record_id=repair_record_id)
                .order_by(RepairPlan.created_at.desc()).all()
            )
            plan = plans[0] if plans else None
            plan_ids = [row.id for row in plans]
            sessions = (
                session.query(DiagnosticSession)
                .filter_by(repair_record_id=repair_record_id).all()
            )
            session_ids = [row.id for row in sessions]
            findings = (
                session.query(DiagnosticFindingRecord)
                .filter(DiagnosticFindingRecord.session_id.in_(session_ids)).all()
                if session_ids else []
            )
            results = (
                session.query(DiagnosticResult)
                .filter(DiagnosticResult.session_id.in_(session_ids)).all()
                if session_ids else []
            )
            observations = (
                session.query(TechnicianObservation)
                .filter(TechnicianObservation.session_id.in_(session_ids)).all()
                if session_ids else []
            )
            verifications = (
                session.query(RepairVerification)
                .filter_by(repair_record_id=repair_record_id)
                .order_by(RepairVerification.created_at.desc()).all()
            )
            reviews = (
                session.query(QAReview).filter_by(repair_record_id=repair_record_id)
                .order_by(QAReview.created_at.desc()).all()
            )
            steps = (
                session.query(RepairStepExecution)
                .filter(RepairStepExecution.plan_id.in_(plan_ids)).all()
                if plan_ids else []
            )
            firmware = None
            if plan and plan.firmware_package_id:
                from app.models.firmware import FirmwarePackage

                package = session.get(FirmwarePackage, plan.firmware_package_id)
                if package:
                    firmware = {
                        "package_id": package.id,
                        "version": package.version,
                        "android_version": package.android_version,
                        "manufacturer": package.manufacturer,
                        "model": package.model,
                        "package_format": package.package_format,
                        "source_classification": getattr(package.source_classification, "value",
                                                         str(package.source_classification)),
                    }
            device_fields = {}
            for diagnostic in sessions:
                payload = _loads(diagnostic.result_json) or {}
                device_fields.update((payload.get("device") or {}).get("fields") or {})
            manufacturer = _field_value(device_fields, "manufacturer")
            model = _field_value(device_fields, "model") or _field_value(device_fields, "device_model")
            codename = _field_value(device_fields, "codename") or _field_value(device_fields, "device_codename")

            symptom_tokens = sorted(_tokens([
                redact_text(record.notes or ""),
                *[redact_text(item.text_redacted or "") for item in observations],
                *[redact_text(item.title or "") for item in results
                  if str(item.status).lower() in {"failed", "warning", "detected"}],
            ]))
            finding_tokens = sorted(_tokens([
                *[redact_text(item.finding_id or "") for item in findings],
                *[redact_text(item.category or "") for item in findings],
                *[redact_text(item.title or "") for item in findings],
            ]))
            action_tokens = sorted(_tokens(
                [item.get("operation_id") or item.get("action") or ""
                 for item in (_loads(plan.actions_json) if plan else [])]
                + [item.operation_id or "" for item in steps]
            ))
            source_refs = (
                [f"diagnostic_session:{item.id}" for item in sessions]
                + [f"finding:{item.id}" for item in findings]
                + [f"repair_plan:{item.id}" for item in plans]
                + [f"verification:{item.id}" for item in verifications]
                + [f"qa_review:{item.id}" for item in reviews]
            )
            qa_outcome = reviews[0].status if reviews else "not_reviewed"
            signoffs = (
                session.query(QASignoff).filter_by(repair_record_id=repair_record_id)
                .order_by(QASignoff.created_at.desc()).all()
            )
            if signoffs:
                qa_outcome = signoffs[0].decision
            preview = safe_preview({
                "reference": record.reference,
                "manufacturer": manufacturer,
                "model": model,
                "codename": codename,
                "category": _category(findings),
                "verification_outcome": verifications[0].verdict if verifications else "not_run",
                "qa_outcome": qa_outcome,
                "notes": record.notes,
            })
            digest_source = {
                "repair_record_id": repair_record_id,
                "reference": record.reference,
                "manufacturer": manufacturer,
                "model": model,
                "codename": codename,
                "symptoms": symptom_tokens,
                "findings": finding_tokens,
                "actions": action_tokens,
                "firmware": firmware,
                "verification_outcome": verifications[0].verdict if verifications else "not_run",
                "qa_outcome": qa_outcome,
            }
            digest = hashlib.sha256(_dumps(digest_source).encode("utf-8")).hexdigest()
            existing = (
                session.query(CaseIndex).filter_by(repair_record_id=repair_record_id).first()
            )
            if existing is None:
                row = CaseIndex(
                    repair_record_id=repair_record_id, actor=actor,
                    reference=record.reference, digest=digest,
                )
                session.add(row)
                session.flush()
            else:
                row = existing
                row.updated_at = datetime.now(UTC)
            row.plan_id = plan.id if plan else None
            row.manufacturer = manufacturer
            row.model = model
            row.codename = codename
            row.category = _category(findings)
            row.symptom_tokens_json = _dumps(symptom_tokens)
            row.finding_tokens_json = _dumps(finding_tokens)
            row.action_tokens_json = _dumps(action_tokens)
            row.firmware_metadata_json = _dumps(firmware or {})
            row.source_refs_json = _dumps(source_refs)
            row.verification_outcome = verifications[0].verdict if verifications else "not_run"
            row.qa_outcome = qa_outcome
            row.notes_redacted = safe_text(record.notes) if record.notes else None
            row.preview_redacted = _dumps(preview)
            row.digest = digest
            session.flush()
            result = row.to_dict()
        self.audit.record(
            "case.indexed", actor=actor, role=role,
            repair_record_id=repair_record_id,
            evidence_ref=f"case_index:{result['id']}", outcome="indexed",
            digest=digest, source_ref_count=len(source_refs),
        )
        return result

    def _require_feedback_role(self, role):
        from .qa_workflow import ROLE_PERMISSIONS

        if "feedback" not in ROLE_PERMISSIONS.get(str(role or "").lower(), set()):
            raise PermissionError(f"role '{role}' cannot index or provide case feedback")

    # ------------------------------------------------------------------- search
    def _rows(self):
        from app.models.quality import CaseIndex

        with get_session(self.db_path) as session:
            return [row.to_dict() for row in session.query(CaseIndex).all()]

    def search(self, *, device=None, category=None, symptom=None, finding=None,
               action=None, outcome=None, qa_status=None, date_from=None,
               date_to=None, limit=50):
        cases = self._rows()
        filters = {
            key: value for key, value in {
                "device": device, "category": category, "symptom": symptom,
                "finding": finding, "action": action, "outcome": outcome,
                "qa_status": qa_status, "date_from": date_from, "date_to": date_to,
            }.items() if value
        }
        device_tokens = _tokens([device or ""])
        symptom_tokens = _tokens([symptom or ""])
        finding_tokens = _tokens([finding or ""])
        action_tokens = _tokens([action or ""])

        def matches(case):
            created = (case.get("created_at") or "")[:10]
            if date_from and created and created < str(date_from):
                return False
            if date_to and created and created > str(date_to):
                return False
            if category and str(case.get("category", "")).lower() != str(category).lower():
                return False
            if outcome and case.get("verification_outcome") != outcome:
                return False
            if qa_status and case.get("qa_outcome") != qa_status:
                return False
            if device_tokens and not device_tokens & _tokens([
                case.get("manufacturer"), case.get("model"), case.get("codename")
            ]):
                return False
            if symptom_tokens and not symptom_tokens & set(case.get("symptoms") or []):
                return False
            if finding_tokens and not finding_tokens & set(case.get("findings") or []):
                return False
            return not (action_tokens and not action_tokens & set(case.get("actions") or []))

        filtered = [case for case in cases if matches(case)]
        filtered.sort(key=lambda item: item.get("created_at") or "", reverse=True)
        previews = [self._preview(case) for case in filtered[:int(limit)]]
        return {
            "status": "ok" if previews else "no_cases_found",
            "scope": {"filters": filters, "record_count": len(previews), "total_matches": len(filtered)},
            "cases": previews,
            "message": None if previews else "No indexed cases match the selected evidence filters.",
        }

    def _preview(self, case):
        preview = dict(_loads(case.get("preview_redacted") or case.get("preview")) or {})
        preview.update({
            "id": case.get("id"),
            "repair_record_id": case.get("repair_record_id"),
            "reference": case.get("reference"),
            "manufacturer": case.get("manufacturer"),
            "model": case.get("model"),
            "codename": case.get("codename"),
            "category": case.get("category"),
            "verification_outcome": case.get("verification_outcome"),
            "qa_outcome": case.get("qa_outcome"),
            "created_at": case.get("created_at"),
            "source_refs": case.get("source_refs") or [],
        })
        return safe_preview(preview)

    def get_case(self, case_id):
        from app.models.quality import CaseFeedback

        case = next((row for row in self._rows() if row["id"] == int(case_id)), None)
        if case is None:
            return None
        with get_session(self.db_path) as session:
            feedback = (
                session.query(CaseFeedback).filter_by(case_id=int(case_id))
                .order_by(CaseFeedback.created_at.desc()).all()
            )
        return {
            "case": self._preview(case),
            "evidence": {
                "symptoms": case.get("symptoms") or [],
                "findings": case.get("findings") or [],
                "actions": case.get("actions") or [],
                "firmware_metadata": case.get("firmware_metadata") or {},
                "source_refs": case.get("source_refs") or [],
                "notes": case.get("notes_redacted"),
                "digest": case.get("digest"),
            },
            "feedback": [row.to_dict() for row in feedback],
            "label": SUGGESTION_LABEL,
        }

    # --------------------------------------------------------------- similarity
    def similar_cases(self, case_id, *, limit=5):
        from app.models.quality import CaseFeedback

        source = next((row for row in self._rows() if row["id"] == int(case_id)), None)
        if source is None:
            return None
        evidence_fields = (
            source.get("manufacturer"), source.get("model"), source.get("codename"),
            source.get("category"), source.get("symptoms"), source.get("findings"),
            source.get("actions"),
        )
        has_evidence = any(_has_evidence(item) for item in evidence_fields)
        if not has_evidence:
            return {
                "status": "insufficient_evidence",
                "scope": {"source_case_id": int(case_id), "record_count": 0},
                "suggestions": [],
                "label": SUGGESTION_LABEL,
                "message": "The indexed case has no device, symptom, finding or action evidence to compare.",
            }
        with get_session(self.db_path) as session:
            feedback = (
                session.query(CaseFeedback).filter_by(source_case_id=int(case_id)).all()
            )
        feedback_by_target = {}
        for row in feedback:
            if row.rating in {"helpful", "relevant"}:
                feedback_by_target[row.case_id] = feedback_by_target.get(row.case_id, 0) + 1

        source_device = [source.get("manufacturer"), source.get("model"), source.get("codename")]
        source_symptoms = set(source.get("symptoms") or [])
        source_findings = set(source.get("findings") or [])
        source_actions = set(source.get("actions") or [])
        suggestions = []
        for case in self._rows():
            if case["id"] == source["id"]:
                continue
            score = 0.0
            reasons = []
            device = [case.get("manufacturer"), case.get("model"), case.get("codename")]
            if all(device) and all(source_device) and device == source_device:
                score += SIMILARITY_RUBRIC["exact_device"]
                reasons.append("Exact manufacturer/model/codename match (+35)")
            elif case.get("model") and source.get("model") and case["model"] == source["model"]:
                score += SIMILARITY_RUBRIC["same_model"]
                reasons.append(f"Same model {case['model']} (+20)")
            elif case.get("manufacturer") and source.get("manufacturer") and case["manufacturer"] == source["manufacturer"]:
                score += SIMILARITY_RUBRIC["same_manufacturer"]
                reasons.append(f"Same manufacturer {case['manufacturer']} (+8)")
            if case.get("category") and case["category"] == source.get("category"):
                score += SIMILARITY_RUBRIC["same_category"]
                reasons.append(f"Same category {case['category']} (+15)")
            finding_overlap = source_findings & set(case.get("findings") or [])
            if finding_overlap:
                weight = round(SIMILARITY_RUBRIC["finding_overlap_max"] * _jaccard(source_findings, set(case.get("findings") or [])), 1)
                score += weight
                reasons.append(f"Shared finding tokens: {', '.join(sorted(finding_overlap)[:4])} (+{weight})")
            symptom_overlap = source_symptoms & set(case.get("symptoms") or [])
            if symptom_overlap:
                weight = round(SIMILARITY_RUBRIC["symptom_overlap_max"] * _jaccard(source_symptoms, set(case.get("symptoms") or [])), 1)
                score += weight
                reasons.append(f"Shared symptom tokens: {', '.join(sorted(symptom_overlap)[:4])} (+{weight})")
            action_overlap = source_actions & set(case.get("actions") or [])
            if action_overlap:
                weight = round(SIMILARITY_RUBRIC["action_overlap_max"] * _jaccard(source_actions, set(case.get("actions") or [])), 1)
                score += weight
                reasons.append(f"Shared action tokens: {', '.join(sorted(action_overlap)[:4])} (+{weight})")
            if case.get("verification_outcome") == source.get("verification_outcome"):
                score += SIMILARITY_RUBRIC["same_verification_outcome"]
                reasons.append(f"Same verification outcome {case['verification_outcome']} (+5)")
            if case.get("qa_outcome") == source.get("qa_outcome"):
                score += SIMILARITY_RUBRIC["same_qa_outcome"]
                reasons.append(f"Same QA outcome {case['qa_outcome']} (+5)")
            bonus = min(
                SIMILARITY_RUBRIC["feedback_bonus_cap"],
                feedback_by_target.get(case["id"], 0) * SIMILARITY_RUBRIC["feedback_bonus_per_rating"],
            )
            if bonus:
                score += bonus
                reasons.append(f"Technician feedback relevant/helpful (+{bonus})")
            if score < MIN_SIMILARITY:
                continue
            suggestions.append({
                **self._preview(case),
                "score": round(min(score, 100.0), 1),
                "match_reasons": reasons,
                "source_case_id": int(case_id),
                "label": SUGGESTION_LABEL,
            })
        suggestions.sort(key=lambda item: (-item["score"], item["id"]))
        return {
            "status": "ok" if suggestions else "no_similar_cases",
            "scope": {
                "source_case_id": int(case_id),
                "record_count": len(suggestions[:int(limit)]),
                "threshold": MIN_SIMILARITY,
                "rubric": SIMILARITY_RUBRIC,
            },
            "suggestions": suggestions[:int(limit)],
            "label": SUGGESTION_LABEL,
            "message": None if suggestions else "No historical cases met the documented similarity threshold.",
        }

    # ----------------------------------------------------------------- feedback
    def record_feedback(self, case_id, *, source_case_id, rating, note=None,
                        actor="local-technician", role="technician"):
        from app.models.quality import CaseFeedback

        self._require_feedback_role(role)
        if rating not in FEEDBACK_RATINGS:
            raise ValueError(f"rating must be one of {', '.join(FEEDBACK_RATINGS)}")
        cases = {row["id"] for row in self._rows()}
        if int(case_id) not in cases or int(source_case_id) not in cases:
            raise ValueError("case_id and source_case_id must reference indexed cases")
        actor = _actor(actor)
        with session_scope(self.db_path) as session:
            row = CaseFeedback(
                case_id=int(case_id), source_case_id=int(source_case_id),
                actor=actor, rating=rating, note_redacted=safe_text(note) if note else None,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self.audit.record(
            "case.feedback_recorded", actor=actor, role=role,
            repair_record_id=self._case_record_id(int(case_id)),
            evidence_ref=f"case_feedback:{result['id']}", outcome=rating,
            case_id=int(case_id), source_case_id=int(source_case_id),
        )
        return result

    def _case_record_id(self, case_id):
        case = next((row for row in self._rows() if row["id"] == int(case_id)), None)
        return case.get("repair_record_id") if case else None


def _field_value(fields, name):
    item = fields.get(name)
    if isinstance(item, dict):
        return item.get("value")
    return None


def _category(findings):
    categories = sorted({item.category for item in findings if getattr(item, "category", None)})
    return categories[0] if categories else "unspecified"


__all__ = ["SIMILARITY_RUBRIC", "SUGGESTION_LABEL", "CaseIntelligenceService"]
