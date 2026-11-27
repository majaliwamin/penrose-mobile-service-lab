"""Facade for Phase 9 controlled repair workflows.

Every modifying step is bound to a repair record, a Phase 8 diagnostic session,
a passed preflight, an explicit typed confirmation and a redacted audit trail.
"""

import hashlib
import json
from datetime import datetime

from app.core.audit import AuditService
from app.core.config import data_dir
from app.core.database import get_session, init_db, session_scope
from app.models.diagnostics import DiagnosticSession, RepairRecord
from app.models.repair import (
    RepairConfirmation,
    RepairPlan,
    RepairPreflight,
    RepairReportArtifact,
    RepairRollback,
    RepairStepExecution,
    RepairVerification,
)
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.redaction import mask_identifier, redact_text, snippet
from app.services.firmware.workspace import FirmwareWorkspaceService

from .action_catalog import (
    FLASH_PARTITION_ALLOWLIST,
    RepairOperationError,
    command_evidence,
    confirmation_phrase,
    get_operation,
    list_operations,
    modifying_allowed,
    require_modifying_allowed,
)
from .command_gateway import RepairCommandGateway
from .preflight import MIN_BATTERY_PERCENT, REQUIRED_ASSERTIONS, PreflightValidator
from .reporting import (
    repair_report_filename,
    write_repair_html_report,
    write_repair_pdf_report,
)
from .verification import RepairVerifier

PLAN_STATUSES = {
    "planned", "preflight_passed", "blocked", "confirmed", "in_progress",
    "awaiting_verification", "completed", "failed", "verified",
    "verification_failed", "verification_inconclusive", "cancelled",
}


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _serial_digest(serial):
    return hashlib.sha256(str(serial or "").encode("utf-8", errors="replace")).hexdigest()


def _actor(value):
    return redact_text(value or "local-technician").strip()[:80] or "local-technician"


class RepairWorkspaceService:
    """Safety-first repair orchestration shared by API, browser and desktop UIs."""

    def __init__(self, db_path=None, diagnostics=None, firmware=None, command_gateway=None,
                 environ=None):
        self.db_path = db_path
        self.environ = environ
        init_db(db_path)
        self.diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
        self.firmware = firmware or FirmwareWorkspaceService(db_path)
        self.commands = command_gateway or RepairCommandGateway(environ=environ)
        self.preflight_validator = PreflightValidator(
            diagnostics=self.diagnostics, firmware=self.firmware, command_gateway=self.commands
        )
        self.verifier = RepairVerifier()
        self.audit = AuditService(db_path)

    # ------------------------------------------------------------------ policy
    def capabilities(self):
        return {
            "modifying_allowed": modifying_allowed(self.environ),
            "environment_flag": "PENROSE_REPAIR_ALLOW_MODIFYING=1",
            "tools": self.commands.capabilities(),
            "operations": list_operations(),
            "required_assertions": REQUIRED_ASSERTIONS,
            "minimum_battery_percent": MIN_BATTERY_PERCENT,
            "safety": (
                "Named operations only. No bootloader, FRP, MDM, ownership or device-protection bypass. "
                "No arbitrary commands, no automatic retries and no mismatched firmware."
            ),
        }

    # ------------------------------------------------------------------ helpers
    def _row(self, model, item_id):
        with get_session(self.db_path) as session:
            row = session.get(model, int(item_id))
            return row.to_dict() if row else None

    def _has_steps(self, plan_id):
        with get_session(self.db_path) as session:
            return bool(
                session.query(RepairStepExecution.id)
                .filter_by(plan_id=int(plan_id)).first()
            )

    def _update_status(self, plan_id, status):
        if status not in PLAN_STATUSES:
            raise ValueError(f"invalid repair plan status: {status}")
        with session_scope(self.db_path) as session:
            row = session.get(RepairPlan, int(plan_id))
            if not row:
                raise ValueError("repair plan was not found")
            row.status = status

    def _record(self, action, entity_type, entity_id, actor, **details):
        safe = {}
        for key, value in details.items():
            if isinstance(value, str):
                safe[key] = snippet(value)
            elif isinstance(value, (list, tuple)):
                safe[key] = [snippet(item) if isinstance(item, str) else item for item in value]
            else:
                safe[key] = value
        return self.audit.record(action, entity_type, entity_id, actor=_actor(actor), **safe)

    def _plan_context(self, plan):
        with get_session(self.db_path) as session:
            repair = session.get(RepairRecord, plan["repair_record_id"])
            diagnostic = session.get(DiagnosticSession, plan["diagnostic_session_id"])
            return {
                "repair_record": repair.to_dict() if repair else None,
                "diagnostic_session": diagnostic.to_dict() if diagnostic else None,
            }

    def _firmware_path(self, plan):
        if not plan.get("firmware_package_id"):
            return None
        package = self.firmware.repository.get(plan["firmware_package_id"])
        if not package:
            raise ValueError("firmware package was not found")
        return package.get("file_path")

    def _expected_confirmation_digest(self, plan, preflight, confirmation_text):
        source = {
            "plan_id": plan["id"],
            "actions": plan.get("actions") or [],
            "device_serial_digest": plan.get("device_serial_digest"),
            "preflight_digest": preflight.get("digest"),
            "confirmation_text": str(confirmation_text or "").strip().upper(),
        }
        return hashlib.sha256(
            json.dumps(source, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()

    # -------------------------------------------------------------------- plan
    def create_plan(self, repair_record_id, diagnostic_session_id, serial, actions,
                    firmware_package_id=None, actor="local-technician", notes=None):
        actor = _actor(actor)
        serial = str(serial or "")
        if not serial:
            raise ValueError("a device serial is required for a repair plan")
        if not isinstance(actions, list) or not actions:
            raise ValueError("at least one repair action is required")
        cleaned_actions = []
        warnings = set()
        needs_firmware = False
        for item in actions:
            if not isinstance(item, dict):
                raise TypeError("each repair action must be an object")
            operation = get_operation(item.get("operation_id"))
            needs_firmware = needs_firmware or operation.requires_firmware
            partition = item.get("partition")
            if operation.requires_partition:
                if partition not in FLASH_PARTITION_ALLOWLIST:
                    raise ValueError("partition is not in the repair allowlist")
            elif partition:
                raise ValueError("partition is only valid for partition-flash operations")
            cleaned_actions.append({
                "operation_id": operation.id,
                "title": operation.title,
                "risk": operation.risk,
                "partition": partition,
            })
            warnings.update(operation.warnings)

        masked = mask_identifier(serial)
        if not masked:
            raise ValueError("device serial could not be masked")
        with get_session(self.db_path) as session:
            repair = session.get(RepairRecord, int(repair_record_id))
            diagnostic = session.get(DiagnosticSession, int(diagnostic_session_id))
            if not repair:
                raise ValueError("repair record was not found")
            if not diagnostic:
                raise ValueError("diagnostic session was not found")
            if diagnostic.repair_record_id not in (None, int(repair_record_id)):
                raise ValueError("diagnostic session belongs to a different repair record")
            if diagnostic.device_serial_masked != masked:
                raise ValueError("diagnostic session does not match this device")
            if needs_firmware and not firmware_package_id:
                raise ValueError("firmware operations require a repository package id")
            if firmware_package_id and not self.firmware.repository.get(firmware_package_id):
                raise ValueError("firmware package was not found")
            row = RepairPlan(
                repair_record_id=int(repair_record_id),
                diagnostic_session_id=int(diagnostic_session_id),
                actor=actor,
                status="planned",
                device_serial_masked=masked,
                device_serial_digest=_serial_digest(serial),
                firmware_package_id=int(firmware_package_id) if firmware_package_id else None,
                actions_json=_dumps(cleaned_actions),
                warnings_json=_dumps(sorted(warnings)),
                notes_redacted=snippet(notes) if notes else None,
                metadata_json=_dumps({
                    "repair_reference": repair.reference,
                    "session_status": diagnostic.status,
                    "operation_count": len(cleaned_actions),
                }),
            )
            session.add(row)
            session.commit()
            session.refresh(row)
            result = row.to_dict()
            needs_link = diagnostic.repair_record_id is None
        if needs_link:
            self.diagnostics.link_session(int(diagnostic_session_id), int(repair_record_id))
        self._record(
            "repair.plan_created", "repair_plan", result["id"], actor,
            repair_record_id=result["repair_record_id"], actions=cleaned_actions,
            masked_device=masked,
        )
        return result

    def list_plans(self, repair_record_id=None, limit=50):
        with get_session(self.db_path) as session:
            query = session.query(RepairPlan)
            if repair_record_id:
                query = query.filter_by(repair_record_id=int(repair_record_id))
            rows = query.order_by(RepairPlan.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def get_plan(self, plan_id):
        return self._row(RepairPlan, plan_id)

    def plan_detail(self, plan_id):
        plan = self.get_plan(plan_id)
        if not plan:
            return None
        linked = self._plan_context(plan)
        with get_session(self.db_path) as session:
            preflights = (
                session.query(RepairPreflight).filter_by(plan_id=plan["id"])
                .order_by(RepairPreflight.created_at.desc()).all()
            )
            confirmations = (
                session.query(RepairConfirmation).filter_by(plan_id=plan["id"])
                .order_by(RepairConfirmation.created_at.desc()).all()
            )
            steps = (
                session.query(RepairStepExecution).filter_by(plan_id=plan["id"])
                .order_by(RepairStepExecution.sequence).all()
            )
            rollbacks = (
                session.query(RepairRollback).filter_by(plan_id=plan["id"])
                .order_by(RepairRollback.created_at).all()
            )
            verifications = (
                session.query(RepairVerification).filter_by(plan_id=plan["id"])
                .order_by(RepairVerification.created_at.desc()).all()
            )
            reports = (
                session.query(RepairReportArtifact).filter_by(plan_id=plan["id"])
                .order_by(RepairReportArtifact.created_at.desc()).all()
            )
            return {
                "plan": plan,
                **linked,
                "preflights": [row.to_dict() for row in preflights],
                "confirmations": [row.to_dict() for row in confirmations],
                "steps": [row.to_dict() for row in steps],
                "rollbacks": [row.to_dict() for row in rollbacks],
                "verifications": [row.to_dict() for row in verifications],
                "reports": [row.to_dict() for row in reports],
            }

    # --------------------------------------------------------------- preflight
    def run_preflight(self, plan_id, serial, assertions=None, actor="local-technician"):
        actor = _actor(actor)
        plan = self.get_plan(plan_id)
        if not plan:
            raise ValueError("repair plan was not found")
        session_data = self.diagnostics.get_session(plan["diagnostic_session_id"])
        if not session_data:
            raise ValueError("diagnostic session was not found")
        devices = self.diagnostics.list_devices()
        result = self.preflight_validator.validate(
            plan=plan,
            session_data=session_data,
            serial=serial,
            assertions=assertions,
            devices=devices.get("devices") or [],
            device_errors=devices.get("errors") or [],
        )
        with session_scope(self.db_path) as db:
            row = RepairPreflight(
                plan_id=plan["id"],
                actor=actor,
                status=result["status"],
                checks_json=_dumps(result["checks"]),
                identity_json=_dumps(result["identity"]),
                compatibility_json=_dumps(result["compatibility"]),
                blockers_json=_dumps(result["blockers"]),
                warnings_json=_dumps(result["warnings"]),
                firmware_snapshot_json=_dumps(result["firmware_snapshot"]),
                digest=result["digest"],
            )
            db.add(row)
            db.flush()
            preflight = row.to_dict()
        self._update_status(plan["id"], "preflight_passed" if result["status"] == "pass" else "blocked")
        self._record(
            "repair.preflight_completed", "repair_plan", plan["id"], actor,
            preflight_id=preflight["id"], status=result["status"],
            blockers=result["blockers"], digest=result["digest"],
            masked_device=plan["device_serial_masked"],
        )
        return preflight

    def get_preflight(self, preflight_id):
        return self._row(RepairPreflight, preflight_id)

    def latest_preflight(self, plan_id):
        with get_session(self.db_path) as session:
            row = (
                session.query(RepairPreflight).filter_by(plan_id=int(plan_id))
                .order_by(RepairPreflight.created_at.desc()).first()
            )
            return row.to_dict() if row else None

    # ------------------------------------------------------------- confirmation
    def record_confirmation(self, plan_id, confirmation_text=None, preflight_id=None,
                            actor="local-technician", warnings_acknowledged=False,
                            assertions=None, notes=None):
        actor = _actor(actor)
        plan = self.get_plan(plan_id)
        if not plan:
            raise ValueError("repair plan was not found")
        preflight = (
            self.get_preflight(preflight_id) if preflight_id else self.latest_preflight(plan_id)
        )
        if not preflight or preflight.get("plan_id") != plan["id"]:
            raise ValueError("a valid preflight for this plan is required")
        if preflight.get("status") != "pass":
            raise ValueError("confirmation requires a passed preflight")
        expected_text = confirmation_phrase(plan["id"])
        if str(confirmation_text or "").strip().upper() != expected_text.upper():
            raise ValueError(f"typed confirmation must be exactly: {expected_text}")
        if not warnings_acknowledged:
            raise ValueError("warnings must be explicitly acknowledged")
        stored_assertions = (preflight.get("identity") or {}).get("assertions") or {}
        selected = dict(stored_assertions)
        if assertions:
            selected.update({key: bool(assertions.get(key)) for key in REQUIRED_ASSERTIONS})
        missing = [label for key, label in REQUIRED_ASSERTIONS.items() if not selected.get(key)]
        if missing:
            raise ValueError("missing assertions: " + "; ".join(missing))
        digest = self._expected_confirmation_digest(plan, preflight, expected_text)
        with session_scope(self.db_path) as session:
            for row in (
                session.query(RepairConfirmation)
                .filter_by(plan_id=plan["id"], status="active").all()
            ):
                row.status = "revoked"
            row = RepairConfirmation(
                plan_id=plan["id"],
                preflight_id=preflight["id"],
                actor=actor,
                status="active",
                text_redacted=redact_text(expected_text)[:255],
                warnings_acknowledged=True,
                assertions_json=_dumps(selected),
                digest=digest,
                notes_redacted=snippet(notes) if notes else None,
            )
            session.add(row)
            session.flush()
            confirmation = row.to_dict()
        self._update_status(plan["id"], "confirmed")
        self._record(
            "repair.confirmation_recorded", "repair_plan", plan["id"], actor,
            confirmation_id=confirmation["id"], preflight_id=preflight["id"],
            digest=digest, masked_device=plan["device_serial_masked"],
        )
        return confirmation

    def get_confirmation(self, confirmation_id):
        return self._row(RepairConfirmation, confirmation_id)

    # ---------------------------------------------------------------- execution
    def execute_plan(self, plan_id, confirmation_id, serial, actor="local-technician"):
        actor = _actor(actor)
        require_modifying_allowed(self.environ)
        plan = self.get_plan(plan_id)
        confirmation = self.get_confirmation(confirmation_id)
        if not plan:
            raise ValueError("repair plan was not found")
        if not confirmation or confirmation.get("plan_id") != plan["id"]:
            raise ValueError("confirmation was not found for this plan")
        if confirmation.get("status") != "active":
            raise ValueError("confirmation is no longer active")
        preflight = self.get_preflight(confirmation.get("preflight_id"))
        latest = self.latest_preflight(plan["id"])
        if not preflight or preflight.get("status") != "pass":
            raise ValueError("confirmation requires a passed preflight")
        if not latest or latest.get("id") != preflight["id"]:
            raise ValueError("a newer preflight exists; record a new confirmation")
        expected_digest = self._expected_confirmation_digest(
            plan, preflight, confirmation.get("confirmation_text") or confirmation_phrase(plan["id"])
        )
        if confirmation.get("digest") != expected_digest:
            raise ValueError("confirmation no longer matches the plan or preflight")
        observed_digest = _serial_digest(serial)
        if observed_digest != plan.get("device_serial_digest"):
            raise ValueError("device serial does not match the confirmed plan")
        if plan.get("status") in {"verified", "completed", "failed", "cancelled"}:
            raise ValueError("this plan has already reached a terminal status")
        if self._has_steps(plan["id"]):
            raise ValueError("this plan has already been executed; create a new plan for another attempt")

        proof = {
            "confirmed": True,
            "confirmation_id": confirmation["id"],
            "digest": confirmation["digest"],
        }
        firmware_path = self._firmware_path(plan)
        self._update_status(plan["id"], "in_progress")
        self._record(
            "repair.execution_started", "repair_plan", plan["id"], actor,
            confirmation_id=confirmation["id"], actions=plan.get("actions") or [],
            masked_device=plan["device_serial_masked"],
        )

        failed = False
        for sequence, action in enumerate(plan.get("actions") or [], start=1):
            operation = get_operation(action["operation_id"])
            args = operation.build_args(
                serial, firmware_path=firmware_path, partition=action.get("partition")
            )
            command = command_evidence(operation.executable, args, serial=serial)
            with session_scope(self.db_path) as session:
                step_row = RepairStepExecution(
                    plan_id=plan["id"], confirmation_id=confirmation["id"],
                    operation_id=operation.id, sequence=sequence, status="running", actor=actor,
                    command_json=_dumps(command), command_digest=command["digest"],
                )
                session.add(step_row)
                session.flush()
                step_id = step_row.id
            self._record(
                "repair.step_started", "repair_step_execution", step_id, actor,
                operation_id=operation.id, command_digest=command["digest"],
            )
            try:
                outcome = self.commands.execute(
                    operation.id, serial, firmware_path=firmware_path,
                    partition=action.get("partition"), proof=proof,
                )
            except (RepairOperationError, OSError) as exc:
                outcome = None
                error = str(exc)
            else:
                error = ""
            with session_scope(self.db_path) as session:
                step = session.get(RepairStepExecution, step_id)
                step.finished_at = datetime.now().astimezone()
                step.result_json = _dumps(outcome.evidence(serial) if outcome else {
                    "returncode": None, "stdout": "", "stderr": "", "ok": False,
                })
                step.status = "succeeded" if outcome and outcome.ok else "failed"
                step.error_redacted = snippet(error) if error else None
                succeeded = step.status == "succeeded"
            if succeeded:
                self._record(
                    "repair.step_completed", "repair_step_execution", step_id, actor,
                    operation_id=operation.id, command_digest=command["digest"],
                )
                continue
            failed = True
            self._record(
                "repair.step_failed", "repair_step_execution", step_id, actor,
                operation_id=operation.id, error=error or "command returned non-zero",
            )
            with session_scope(self.db_path) as session:
                step = session.get(RepairStepExecution, step_id)
                step.rollback_attempted = True
            self._rollback(
                step_id=step_id, plan=plan, confirmation=confirmation, serial=serial,
                actor=actor, reason=error or "Step failed; safe rollback attempted.",
            )
            break

        final_status = "failed" if failed else "awaiting_verification"
        self._update_status(plan["id"], final_status)
        self._record(
            "repair.execution_failed" if failed else "repair.execution_completed",
            "repair_plan", plan["id"], actor, final_status=final_status,
            masked_device=plan["device_serial_masked"],
        )
        return self.plan_detail(plan["id"])

    def _rollback(self, step_id, plan, confirmation, serial, actor, reason):
        step = self.get_step(step_id)
        operation = get_operation(step["operation_id"])
        rollback_id = operation.rollback_id
        with session_scope(self.db_path) as session:
            row = RepairRollback(
                step_id=step_id, plan_id=plan["id"], actor=actor,
                operation_id=rollback_id or "none",
                status="attempted" if rollback_id else "unavailable",
                reason_redacted=snippet(reason),
            )
            session.add(row)
            session.flush()
            rollback_id_row = row.id
        self._record(
            "repair.rollback_attempted" if rollback_id else "repair.rollback_unavailable",
            "repair_rollback", rollback_id_row, actor,
            step_id=step_id, operation_id=rollback_id or "none",
            reason=reason,
        )
        if not rollback_id:
            return self.get_rollback(rollback_id_row)
        proof = {
            "confirmed": True,
            "confirmation_id": confirmation["id"],
            "digest": confirmation["digest"],
        }
        rollback_operation = get_operation(rollback_id)
        args = rollback_operation.build_args(serial)
        command = command_evidence(rollback_operation.executable, args, serial=serial)
        try:
            outcome = self.commands.execute(
                rollback_id, serial, proof=proof, timeout=rollback_operation.timeout
            )
            result = outcome.evidence(serial)
            status = "succeeded" if outcome.ok else "failed"
        except (RepairOperationError, OSError) as exc:
            result = {"returncode": None, "stdout": "", "stderr": "", "ok": False}
            status = "failed"
            self._record("repair.rollback_failed", "repair_rollback", rollback_id_row, actor,
                         error=str(exc))
        with session_scope(self.db_path) as session:
            row = session.get(RepairRollback, rollback_id_row)
            row.command_json = _dumps(command)
            row.command_digest = command["digest"]
            row.result_json = _dumps(result)
            row.status = status
        return self.get_rollback(rollback_id_row)

    def attempt_rollback(self, step_id, confirmation_id, serial, actor="local-technician",
                         reason="Manual rollback requested by technician."):
        actor = _actor(actor)
        require_modifying_allowed(self.environ)
        step = self.get_step(step_id)
        if not step:
            raise ValueError("repair step was not found")
        confirmation = self.get_confirmation(confirmation_id)
        plan = self.get_plan(step["plan_id"])
        if not plan:
            raise ValueError("repair plan was not found")
        if not confirmation or confirmation.get("plan_id") != plan["id"] or confirmation.get("status") != "active":
            raise ValueError("an active confirmation for this plan is required")
        bound_preflight = self.get_preflight(confirmation.get("preflight_id"))
        latest_preflight = self.latest_preflight(plan["id"])
        if not bound_preflight or bound_preflight.get("status") != "pass":
            raise ValueError("confirmation requires a passed preflight")
        if not latest_preflight or latest_preflight.get("id") != bound_preflight["id"]:
            raise ValueError("a newer preflight exists; record a new confirmation")
        if _serial_digest(serial) != plan.get("device_serial_digest"):
            raise ValueError("device serial does not match the confirmed plan")
        result = self._rollback(
            step_id=step_id, plan=plan, confirmation=confirmation, serial=serial,
            actor=actor, reason=reason,
        )
        self._record("repair.manual_rollback", "repair_rollback", result["id"], actor,
                     step_id=step_id)
        return result

    def get_step(self, step_id):
        return self._row(RepairStepExecution, step_id)

    def get_rollback(self, rollback_id):
        return self._row(RepairRollback, rollback_id)

    def list_steps(self, plan_id=None, limit=100):
        with get_session(self.db_path) as session:
            query = session.query(RepairStepExecution)
            if plan_id:
                query = query.filter_by(plan_id=int(plan_id))
            rows = query.order_by(RepairStepExecution.sequence).limit(limit).all()
            return [row.to_dict() for row in rows]

    def list_rollbacks(self, plan_id=None, limit=100):
        with get_session(self.db_path) as session:
            query = session.query(RepairRollback)
            if plan_id:
                query = query.filter_by(plan_id=int(plan_id))
            rows = query.order_by(RepairRollback.created_at).limit(limit).all()
            return [row.to_dict() for row in rows]

    # -------------------------------------------------------------- verification
    def verify_plan(self, plan_id, after_session_id, actor="local-technician"):
        actor = _actor(actor)
        plan = self.get_plan(plan_id)
        if not plan:
            raise ValueError("repair plan was not found")
        before = self.diagnostics.get_session(plan["diagnostic_session_id"])
        after = self.diagnostics.get_session(after_session_id)
        if not before or not after:
            raise ValueError("before and after diagnostic sessions are required")
        if after.get("repair_record_id") != plan["repair_record_id"]:
            after = self.diagnostics.link_session(int(after_session_id), plan["repair_record_id"])
        result = self.verifier.compare(before, after, plan)
        with session_scope(self.db_path) as session:
            row = RepairVerification(
                plan_id=plan["id"], repair_record_id=plan["repair_record_id"],
                before_session_id=before["id"], after_session_id=after["id"],
                actor=actor, verdict=result["verdict"],
                summary_json=_dumps(result["summary"]),
                comparison_json=_dumps(result["comparison"]),
                evidence_json=_dumps(result["evidence"]),
                limitations_json=_dumps(result["limitations"]),
            )
            session.add(row)
            session.flush()
            verification = row.to_dict()
        status = {
            "passed": "verified",
            "failed": "verification_failed",
            "inconclusive": "verification_inconclusive",
        }[result["verdict"]]
        self._update_status(plan["id"], status)
        self._record(
            "repair.verification_recorded", "repair_plan", plan["id"], actor,
            verification_id=verification["id"], verdict=result["verdict"],
            before_session_id=before["id"], after_session_id=after["id"],
        )
        return verification

    def get_verification(self, verification_id):
        return self._row(RepairVerification, verification_id)

    # ------------------------------------------------------------------ report
    def export_report(self, plan_id, report_format="html", actor="local-technician"):
        actor = _actor(actor)
        report_format = str(report_format).lower()
        if report_format not in {"html", "pdf"}:
            raise ValueError("report format must be html or pdf")
        detail = self.plan_detail(plan_id)
        if not detail:
            raise ValueError("repair plan was not found")
        context = {
            **detail,
            "preflight": detail["preflights"][0] if detail["preflights"] else {},
            "verification": detail["verifications"][0] if detail["verifications"] else {},
        }
        target_dir = data_dir() / "repair_reports"
        target_dir.mkdir(parents=True, exist_ok=True)
        filename = repair_report_filename(
            detail["plan"]["id"], detail["plan"]["created_at"], report_format
        )
        path = target_dir / filename
        writer = write_repair_html_report if report_format == "html" else write_repair_pdf_report
        writer(context, path)
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        with session_scope(self.db_path) as session:
            row = RepairReportArtifact(
                plan_id=detail["plan"]["id"],
                repair_record_id=detail["plan"]["repair_record_id"],
                actor=actor,
                format=report_format,
                path=str(path.resolve()),
                checksum_sha256=checksum,
                metadata_json=_dumps({"size_bytes": path.stat().st_size, "filename": filename}),
            )
            session.add(row)
            session.flush()
            artifact = row.to_dict()
        self._record(
            "repair.report_exported", "repair_plan", detail["plan"]["id"], actor,
            artifact_id=artifact["id"], format=report_format,
            filename=artifact["metadata"].get("filename"),
        )
        return artifact

    def list_reports(self, plan_id=None, limit=50):
        with get_session(self.db_path) as session:
            query = session.query(RepairReportArtifact)
            if plan_id:
                query = query.filter_by(plan_id=int(plan_id))
            rows = query.order_by(RepairReportArtifact.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def get_report(self, artifact_id):
        return self._row(RepairReportArtifact, artifact_id)


__all__ = ["PLAN_STATUSES", "RepairWorkspaceService"]
