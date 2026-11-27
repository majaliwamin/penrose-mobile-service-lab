"""Phase 14 pilot validation plans, runs, checklist results and signoff.

This service records technician-entered or system-derived evidence. It never
runs device commands and never invents a result: checklist items start as
``not_run`` and move only when a result or an explicit unavailable reason is
recorded.
"""

from datetime import UTC, datetime
from typing import ClassVar

from app.core.database import get_session, session_scope
from app.models.pilot import (
    KnownLimitation,
    ReleaseBlocker,
    ValidationEvidence,
    ValidationItem,
    ValidationPlan,
    ValidationRun,
)
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.rbac_service import RBACService

from .common import (
    BLOCKER_STATUSES,
    EVIDENCE_STATUSES,
    FEEDBACK_SEVERITIES,
    canonical_json,
    identity_context,
    redact,
    redact_json,
    require_choice,
    require_text,
)

PILOT_SCOPES = ("pilot", "release_candidate", "regression", "documentation")

ANDROID_HARDWARE_TEMPLATE = "android_hardware"

# Required evidence for a truthful hardware-pilot gate. These are checklist
# case types, not device actions. The service never connects to a device to
# populate them; a technician must record real observed output and evidence.
HARDWARE_REQUIRED_CASE_TYPES = (
    "usb_adb", "usb_fastboot", "usb_matrix", "wifi_adb",
    "wireless_pairing", "bluetooth", "instruments", "scope_safety",
)

HARDWARE_CHECKLIST_INSTRUCTIONS = (
    {
        "case_type": "usb_adb",
        "title": "Physical Android USB ADB session reviewed",
        "windows_steps": (
            "On Windows, install the Android platform-tools, connect one real "
            "Android device by USB, and run `adb devices -l` from a terminal. "
            "Record the redacted command output and an evidence reference."
        ),
        "required_tools": "Windows host, USB cable, Android platform-tools, physical Android device",
    },
    {
        "case_type": "usb_fastboot",
        "title": "Physical Android USB Fastboot state reviewed",
        "windows_steps": (
            "With explicit technician control of a real device, enter Fastboot "
            "and run `fastboot devices`. Record only redacted observed output. "
            "No flashing, unlock, wipe or partition write is performed."
        ),
        "required_tools": "Windows host, USB cable, Android platform-tools, physical Android device",
    },
    {
        "case_type": "usb_matrix",
        "title": "Multiple USB cables, ports and hubs reviewed",
        "windows_steps": (
            "Test at least two cables and two host ports or a powered hub with "
            "the same device. Record each cable/port/hub label and the observed "
            "enumeration result; do not record IMEI or serial numbers."
        ),
        "required_tools": "At least two USB cables and two ports or a powered USB hub",
    },
    {
        "case_type": "wifi_adb",
        "title": "Wi-Fi ADB on the same network or MiFi reviewed",
        "windows_steps": (
            "Place the Windows host and the real Android device on the same "
            "trusted network or MiFi. Use the existing connectivity panel to "
            "review connect/disconnect evidence. Do not enable auto-connect."
        ),
        "required_tools": "Trusted same-network Wi-Fi or MiFi and physical Android device",
    },
    {
        "case_type": "wireless_pairing",
        "title": "Android 11+ wireless debugging pairing reviewed",
        "windows_steps": (
            "On Android 11 or later, review wireless debugging pairing using "
            "the one-time six-digit code entered only in the system prompt. "
            "Never store, log or export the pairing code."
        ),
        "required_tools": "Android 11+ device with wireless debugging available",
    },
    {
        "case_type": "bluetooth",
        "title": "Bluetooth capability assessed with manual metadata",
        "windows_steps": (
            "Use the existing Bluetooth assessment state. Record whether an "
            "adapter was present and what manual metadata was reviewed. The "
            "transport remains unsupported; do not claim a pass without evidence."
        ),
        "required_tools": "Windows Bluetooth adapter if available; manual metadata otherwise",
    },
    {
        "case_type": "instruments",
        "title": "Optional instrument adapters assessed",
        "windows_steps": (
            "Review the instrument capability panel. Install the optional "
            "drivers only if a real bench instrument will be used. Record "
            "unavailable with a reason when no instrument is physically present."
        ),
        "required_tools": "Optional PySerial, PyUSB, HIDAPI, PyVISA and real instrument",
    },
    {
        "case_type": "scope_safety",
        "title": "Scope, environment, limitations and safety boundary recorded",
        "windows_steps": (
            "For every hardware item, set the scope/environment JSON with host, "
            "transport, device label and test scope. Record observed output, a "
            "reason for any non-pass state, evidence reference and limitations. "
            "No device modification or flashing is permitted."
        ),
        "required_tools": "Windows host and redacted evidence store",
    },
)

CHECKLIST_TEMPLATES = {
    "generic": (
        ("preflight", "Deployment preflight completed on the target Windows host", "preflight"),
        ("evidence", "Redacted evidence reference attached to each checklist result", "evidence"),
        ("feedback", "Pilot feedback triaged and linked to a disposition", "feedback"),
        ("regression", "Regression reference recorded for each incorporated change", "regression"),
    ),
    "release_candidate": (
        ("migrations", "Alembic head matches the release schema", "migrations"),
        ("preflight", "Deployment preflight has no blocking failures", "preflight"),
        ("rbac", "Local administrator bootstrap and RBAC permissions verified", "rbac"),
        ("backup", "Backup manifest and SHA-256 validated", "backup"),
        ("audit", "Phase 11 and Phase 10 audit chains verified", "audit"),
        ("tests", "Documented pytest/ruff/compileall commands passed", "test"),
        ("packaging", "Windows launcher and static UI assets packaged", "packaging"),
        ("hardware", "Android pilot device check completed", "hardware"),
    ),
    "connectivity": (
        ("usb", "USB ADB and Fastboot discovery reviewed", "hardware"),
        ("wifi", "Wi-Fi ADB connect/disconnect reviewed", "hardware"),
        ("bluetooth", "Bluetooth unsupported state confirmed", "hardware"),
        ("safety", "No auto-connect, auto-pair or device modification observed", "safety"),
    ),
    "backup_restore": (
        ("backup", "Backup created with a SHA-256 manifest", "backup"),
        ("restore", "Restore dry-run/confirmation workflow reviewed", "backup"),
        ("safety", "Pre-restore safety backup and audit records verified", "audit"),
    ),
    ANDROID_HARDWARE_TEMPLATE: tuple(
        (item["case_type"], item["title"], "hardware")
        for item in HARDWARE_CHECKLIST_INSTRUCTIONS
    ),
}


class PilotValidationError(ValueError):
    """Raised when a validation record fails explicit policy checks."""


class PilotValidationService:
    ACTION_PERMISSIONS: ClassVar[dict[str, str]] = {
        "view": "pilot.view",
        "plan_create": "pilot.run",
        "run_start": "pilot.run",
        "result_record": "pilot.run",
        "evidence_attach": "pilot.run",
        "signoff": "pilot.signoff",
        "feedback": "pilot.run",
        "blocker_create": "pilot.run",
        "blocker_resolve": "pilot.run",
        "blocker_waive": "release.prepare",
        "limitation_add": "pilot.run",
    }

    def __init__(self, db_path=None, *, audit=None, rbac=None):
        self.db_path = db_path
        self.audit = audit or AdminAuditService(db_path)
        self.rbac = rbac or RBACService(db_path)

    # --------------------------------------------------------------- internal
    def _require(self, identity, action):
        permission = self.ACTION_PERMISSIONS[action]
        role = identity_context(identity)[1]
        try:
            self.rbac.require(role, permission)
        except PermissionError:
            actor = identity_context(identity)[0]
            self._audit(
                "release.blocked", actor=actor, role=role, target_type=action,
                target_id="", outcome="permission_denied", permission=permission,
            )
            raise
        return identity_context(identity)

    def _audit(self, action, *, actor, role, target_type, target_id, outcome,
               evidence_ref="", **details):
        return self.audit.record_lifecycle(
            action, actor=actor, role=role, target_type=target_type,
            target_id=str(target_id), outcome=outcome, evidence_ref=evidence_ref,
            **details,
        )

    @staticmethod
    def _plan(session, plan_id):
        row = session.get(ValidationPlan, plan_id)
        if row is None:
            raise PilotValidationError(f"validation plan {plan_id} was not found")
        return row

    @staticmethod
    def _run(session, run_id):
        row = session.get(ValidationRun, run_id)
        if row is None:
            raise PilotValidationError(f"validation run {run_id} was not found")
        return row

    @staticmethod
    def _item(session, item_id):
        row = session.get(ValidationItem, item_id)
        if row is None:
            raise PilotValidationError(f"validation item {item_id} was not found")
        return row

    # ------------------------------------------------------------------- plans
    def create_plan(self, *, title, scope, release_candidate, template="generic",
                    description="", identity=None):
        actor, role = self._require(identity, "plan_create")
        title = require_text(title, "title", 160)
        scope = require_choice(scope, PILOT_SCOPES, "scope")
        release_candidate = require_text(release_candidate, "release_candidate", 80)
        template = require_choice(template, CHECKLIST_TEMPLATES, "template")
        with session_scope(self.db_path) as session:
            row = ValidationPlan(
                title=title, scope=scope, release_candidate=release_candidate,
                template=template, description_redacted=redact(description, 2000),
                status="draft", created_by=actor,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.plan_created", actor=actor, role=role, target_type="validation_plan",
            target_id=result["id"], outcome="created", evidence_ref=f"validation_plan:{result['id']}",
            template=template, scope=scope, release_candidate=release_candidate,
        )
        return result

    def list_plans(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            rows = session.query(ValidationPlan).order_by(ValidationPlan.id.desc()).all()
            return [row.to_dict() for row in rows]

    def get_plan(self, plan_id, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            plan = self._plan(session, plan_id)
            runs = (
                session.query(ValidationRun)
                .filter(ValidationRun.plan_id == plan_id)
                .order_by(ValidationRun.id.desc()).all()
            )
            items = (
                session.query(ValidationItem)
                .filter(ValidationItem.plan_id == plan_id)
                .order_by(ValidationItem.id).all()
            )
            return {
                **plan.to_dict(),
                "runs": [row.to_dict() for row in runs],
                "items": [row.to_dict() for row in items],
            }

    # -------------------------------------------------------------------- runs
    def start_run(self, plan_id, *, environment=None, identity=None):
        actor, role = self._require(identity, "run_start")
        with session_scope(self.db_path) as session:
            plan = self._plan(session, plan_id)
            run = ValidationRun(
                plan_id=plan.id, status="in_progress", actor=actor,
                environment_json=canonical_json(redact_json(environment or {})),
                evidence_ref=f"validation_run:planned:{plan.id}",
            )
            session.add(run)
            session.flush()
            for case_type, title, category in CHECKLIST_TEMPLATES[plan.template]:
                session.add(ValidationItem(
                    run_id=run.id, plan_id=plan.id, title=title, category=category,
                    case_type=case_type, status="not_run", actor=actor,
                    limitations_redacted="No result recorded yet.",
                    reason_redacted="No result recorded yet.",
                ))
            plan.status = "in_progress"
            session.flush()
            result = run.to_dict()
        self._audit(
            "pilot.run_started", actor=actor, role=role, target_type="validation_run",
            target_id=result["id"], outcome="started", evidence_ref=result["evidence_ref"],
            plan_id=plan_id, template=plan.template,
        )
        return result

    def list_runs(self, *, plan_id=None, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            query = session.query(ValidationRun)
            if plan_id:
                query = query.filter(ValidationRun.plan_id == plan_id)
            return [row.to_dict() for row in query.order_by(ValidationRun.id.desc()).all()]

    def get_run(self, run_id, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            run = self._run(session, run_id)
            items = (
                session.query(ValidationItem)
                .filter(ValidationItem.run_id == run_id)
                .order_by(ValidationItem.id).all()
            )
            evidence = (
                session.query(ValidationEvidence)
                .filter(ValidationEvidence.run_id == run_id)
                .order_by(ValidationEvidence.id).all()
            )
            return {
                **run.to_dict(),
                "items": [row.to_dict() for row in items],
                "evidence": [row.to_dict() for row in evidence],
            }

    def list_items(self, *, run_id=None, status=None, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            query = session.query(ValidationItem)
            if run_id:
                query = query.filter(ValidationItem.run_id == run_id)
            if status:
                query = query.filter(ValidationItem.status == status)
            return [row.to_dict() for row in query.order_by(ValidationItem.id).all()]

    # ----------------------------------------------------------------- results
    def record_result(self, item_id, *, status, observed="", notes="", limitations="",
                      evidence_ref="", case_id="", regression_ref="",
                      environment=None, reason="", identity=None):
        actor, role = self._require(identity, "result_record")
        status = require_choice(status, EVIDENCE_STATUSES, "status")
        if status not in {"not_run", "unavailable"} and not evidence_ref:
            raise PilotValidationError("evidence_ref is required for a recorded result")
        if status == "unavailable" and not limitations:
            raise PilotValidationError("limitations are required when status is unavailable")
        with session_scope(self.db_path) as session:
            item = self._item(session, item_id)
            plan = self._plan(session, item.plan_id)
            is_hardware = item.category == "hardware" and plan.template == ANDROID_HARDWARE_TEMPLATE
            if is_hardware:
                scope = redact_json(environment or {})
                if not scope:
                    raise PilotValidationError(
                        "scope/environment is required for hardware checklist results"
                    )
                if status != "pass" and not reason:
                    raise PilotValidationError(
                        "reason is required for non-pass hardware checklist results"
                    )
            item.status = status
            item.observed_redacted = redact(observed, 2000)
            item.notes_redacted = redact(notes, 2000)
            item.limitations_redacted = redact(limitations, 2000) or (
                "No limitation recorded." if is_hardware else ""
            )
            item.reason_redacted = redact(reason, 2000) or (
                "Passed with recorded evidence." if status == "pass" and is_hardware else ""
            )
            item.evidence_ref = redact(evidence_ref, 240)
            item.case_id = redact(case_id, 120)
            item.regression_ref = redact(regression_ref, 240)
            item.environment_json = canonical_json(redact_json(environment or {}))
            item.actor = actor
            session.flush()
            run = self._run(session, item.run_id)
            if run.status == "draft":
                run.status = "in_progress"
            result = item.to_dict()
        self._audit(
            "pilot.result_recorded", actor=actor, role=role, target_type="validation_item",
            target_id=item_id, outcome=status, evidence_ref=result["evidence_ref"],
            run_id=result["run_id"], category=result["category"],
            reason=result.get("reason", ""),
        )
        return result

    def attach_evidence(self, run_id, *, reference, sha256, artifact_type="reference",
                        source="technician", preview="", item_id=None, identity=None):
        actor, role = self._require(identity, "evidence_attach")
        reference = require_text(reference, "reference", 240)
        sha256 = str(sha256 or "").strip().lower()
        if len(sha256) != 64 or any(char not in "0123456789abcdef" for char in sha256):
            raise PilotValidationError("sha256 must be a 64-character hex digest")
        with session_scope(self.db_path) as session:
            self._run(session, run_id)
            if item_id:
                item = self._item(session, item_id)
                if item.run_id != run_id:
                    raise PilotValidationError("item does not belong to this run")
            row = ValidationEvidence(
                run_id=run_id, item_id=item_id, artifact_type=redact(artifact_type, 60),
                reference_redacted=reference, sha256=sha256, source=redact(source, 120),
                captured_by=actor, preview_redacted=redact(preview, 2000),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.evidence_attached", actor=actor, role=role, target_type="validation_evidence",
            target_id=result["id"], outcome="attached", evidence_ref=reference,
            artifact_type=result["artifact_type"], sha256=sha256,
        )
        return result

    def sign_off(self, run_id, *, summary, unresolved_risks="none identified",
                 identity=None):
        actor, role = self._require(identity, "signoff")
        summary = require_text(summary, "summary", 2000)
        unresolved_risks = require_text(unresolved_risks, "unresolved_risks", 2000)
        with session_scope(self.db_path) as session:
            run = self._run(session, run_id)
            items = (
                session.query(ValidationItem)
                .filter(ValidationItem.run_id == run_id).all()
            )
            if not items:
                raise PilotValidationError("a run must contain checklist items before signoff")
            statuses = {item.status for item in items}
            if "fail" in statuses:
                decision = "failed"
            elif "blocked" in statuses or statuses & {"not_run", "unavailable"}:
                decision = "blocked"
            elif "warning" in statuses:
                decision = "passed_with_warnings"
            else:
                decision = "passed"
            run.status = decision
            run.summary_redacted = redact(summary, 2000)
            run.unresolved_risks_redacted = redact(unresolved_risks, 2000)
            run.signed_off_at = datetime.now(UTC)
            run.actor = actor
            run.evidence_ref = f"validation_run:{run_id}:signoff"
            session.flush()
            result = run.to_dict()
        self._audit(
            "pilot.run_signed_off", actor=actor, role=role, target_type="validation_run",
            target_id=run_id, outcome=decision, evidence_ref=result["evidence_ref"],
            unresolved_risks=unresolved_risks,
        )
        return result

    # ---------------------------------------------------------------- blockers
    def create_blocker(self, *, title, severity, rationale="", source_type="validation",
                       source_id="", scope="", identity=None):
        actor, role = self._require(identity, "blocker_create")
        title = require_text(title, "title", 200)
        severity = require_choice(severity, FEEDBACK_SEVERITIES, "severity")
        with session_scope(self.db_path) as session:
            row = ReleaseBlocker(
                title_redacted=title, severity=severity, rationale_redacted=redact(rationale, 2000),
                source_type=redact(source_type, 60), source_id=redact(source_id, 160),
                scope=redact(scope, 160), status="open", actor=actor, role=role,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.blocker_created", actor=actor, role=role, target_type="release_blocker",
            target_id=result["id"], outcome=severity, evidence_ref=f"release_blocker:{result['id']}",
        )
        return result

    def list_blockers(self, *, status=None, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            query = session.query(ReleaseBlocker)
            if status:
                query = query.filter(ReleaseBlocker.status == require_choice(
                    status, BLOCKER_STATUSES, "status"
                ))
            return [row.to_dict() for row in query.order_by(ReleaseBlocker.id.desc()).all()]

    def _blocker(self, session, blocker_id):
        row = session.get(ReleaseBlocker, blocker_id)
        if row is None:
            raise PilotValidationError(f"release blocker {blocker_id} was not found")
        return row

    def resolve_blocker(self, blocker_id, *, rationale="", regression_ref="",
                        identity=None):
        actor, role = self._require(identity, "blocker_resolve")
        with session_scope(self.db_path) as session:
            row = self._blocker(session, blocker_id)
            if row.status == "waived":
                raise PilotValidationError("a waived blocker must be reopened before resolution")
            row.status = "resolved"
            row.rationale_redacted = redact(rationale, 2000)
            row.regression_ref = redact(regression_ref, 240)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.blocker_resolved", actor=actor, role=role, target_type="release_blocker",
            target_id=blocker_id, outcome="resolved", evidence_ref=f"release_blocker:{blocker_id}",
        )
        return result

    def waive_blocker(self, blocker_id, *, justification, scope, regression_ref="",
                      identity=None):
        actor, role = self._require(identity, "blocker_waive")
        justification = require_text(justification, "justification", 2000)
        scope = require_text(scope, "scope", 160)
        with session_scope(self.db_path) as session:
            row = self._blocker(session, blocker_id)
            row.status = "waived"
            row.waiver_actor = actor
            row.waiver_at = datetime.now(UTC)
            row.waiver_justification_redacted = redact(justification, 2000)
            row.waiver_scope = scope
            row.regression_ref = redact(regression_ref, 240)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.blocker_waived", actor=actor, role=role, target_type="release_blocker",
            target_id=blocker_id, outcome="waived", evidence_ref=f"release_blocker:{blocker_id}",
            scope=scope,
        )
        return result

    # ------------------------------------------------------------- limitations
    def add_limitation(self, *, title, detail="", evidence_ref="", status="open",
                       identity=None):
        actor, role = self._require(identity, "limitation_add")
        title = require_text(title, "title", 200)
        status = require_choice(status, ("open", "accepted", "resolved"), "status")
        with session_scope(self.db_path) as session:
            row = KnownLimitation(
                version="phase14", title_redacted=title,
                detail_redacted=redact(detail, 2000), evidence_ref=redact(evidence_ref, 240),
                status=status, actor=actor,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "pilot.limitation_added", actor=actor, role=role, target_type="known_limitation",
            target_id=result["id"], outcome=status, evidence_ref=result["evidence_ref"],
        )
        return result

    def list_limitations(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            return [
                row.to_dict() for row in session.query(KnownLimitation)
                .order_by(KnownLimitation.id.desc()).all()
            ]

    # ------------------------------------------------------------------ export
    def evidence_summary(self):
        """Unauthenticated internal evidence summary used by release services."""
        with get_session(self.db_path) as session:
            plans = session.query(ValidationPlan).all()
            items = session.query(ValidationItem).all()
            runs = session.query(ValidationRun).all()
            blockers = session.query(ReleaseBlocker).all()
            evidence = session.query(ValidationEvidence).all()
        statuses = {}
        categories = {}
        category_statuses = {}
        case_type_statuses = {}
        for row in items:
            statuses[row.status] = statuses.get(row.status, 0) + 1
            categories[row.category] = categories.get(row.category, 0) + 1
            bucket = category_statuses.setdefault(row.category, {})
            bucket[row.status] = bucket.get(row.status, 0) + 1
            case_bucket = case_type_statuses.setdefault(row.case_type, {})
            case_bucket[row.status] = case_bucket.get(row.status, 0) + 1
        return {
            "plans": len(plans),
            "runs": len(runs),
            "items": len(items),
            "status_counts": statuses,
            "category_counts": categories,
            "category_status_counts": category_statuses,
            "case_type_status_counts": case_type_statuses,
            "evidence_count": len(evidence),
            "blockers": {
                "open": sum(1 for row in blockers if row.status == "open"),
                "waived": sum(1 for row in blockers if row.status == "waived"),
                "resolved": sum(1 for row in blockers if row.status == "resolved"),
            },
        }

    def export_rows(self):
        with get_session(self.db_path) as session:
            plans = session.query(ValidationPlan).all()
            runs = session.query(ValidationRun).all()
            items = session.query(ValidationItem).all()
            blockers = session.query(ReleaseBlocker).all()
            limitations = session.query(KnownLimitation).all()
        return {
            "plans": [row.to_dict() for row in plans],
            "runs": [row.to_dict() for row in runs],
            "items": [row.to_dict() for row in items],
            "blockers": [row.to_dict() for row in blockers],
            "limitations": [row.to_dict() for row in limitations],
        }

    def snapshot(self, identity=None):
        self._require(identity, "view")
        data = self.export_rows()
        data["summary"] = self.evidence_summary()
        data["safety"] = (
            "Pilot validation records technician-entered or system-derived evidence. "
            "No device command is issued by this workflow."
        )
        return data


__all__ = [
    "ANDROID_HARDWARE_TEMPLATE", "CHECKLIST_TEMPLATES",
    "HARDWARE_CHECKLIST_INSTRUCTIONS", "HARDWARE_REQUIRED_CASE_TYPES",
    "PILOT_SCOPES", "PilotValidationError", "PilotValidationService",
]
