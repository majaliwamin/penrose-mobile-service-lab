"""Pilot validation, feedback and release readiness routes."""

from app import __version__
from app.api.errors import APIError
from app.services.pilot.common import (
    EVIDENCE_STATUSES,
    EXPORT_FORMATS,
    SIGNOFF_STATUSES,
)
from app.services.pilot.pilot_validation_service import (
    HARDWARE_CHECKLIST_INSTRUCTIONS,
    HARDWARE_REQUIRED_CASE_TYPES,
)


class PilotRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_pilot(self, path, query):
        security = self.security
        if path.startswith("/api/pilot"):
            permission = self._pilot_permission(path, "GET")
            identity = self._pilot_identity(query=query, path=path, permission=permission)
            if path == "/api/pilot/capabilities":
                return 200, {
                    "version": "phase14",
                    "app_version": __version__,
                    "evidence_statuses": list(EVIDENCE_STATUSES),
                    "signoff_states": list(SIGNOFF_STATUSES),
                    "export_formats": list(EXPORT_FORMATS),
                    "device_modification": "disabled",
                    "imei_tracking": "not_implemented",
                    "external_telemetry": "disabled",
                    "hardware_checklist_template": "android_hardware",
                    "hardware_required_case_types": list(HARDWARE_REQUIRED_CASE_TYPES),
                    "hardware_instructions": HARDWARE_CHECKLIST_INSTRUCTIONS,
                    "hardware_validation_state": "not_run_unless_real_evidence_is_recorded",
                }
            if path == "/api/pilot":
                return 200, self.pilot.snapshot(identity)
            if path == "/api/pilot/plans":
                return 200, {"plans": self.pilot.list_plans(identity)}
            if path.startswith("/api/pilot/plans/"):
                return 200, self.pilot.get_plan(
                    self._as_int(path.rsplit("/", 1)[-1], "plan_id"), identity
                )
            if path == "/api/pilot/runs":
                plan_id = self._query_value(query, "plan_id")
                return 200, {"runs": self.pilot.list_runs(
                    plan_id=self._as_int(plan_id, "plan_id") if plan_id else None,
                    identity=identity,
                )}
            if path.startswith("/api/pilot/runs/"):
                return 200, self.pilot.get_run(
                    self._as_int(path.rsplit("/", 1)[-1], "run_id"), identity
                )
            if path == "/api/pilot/items":
                run_id = self._query_value(query, "run_id")
                return 200, {"items": self.pilot.list_items(
                    run_id=self._as_int(run_id, "run_id") if run_id else None,
                    status=self._query_value(query, "status"), identity=identity,
                )}
            if path == "/api/pilot/feedback":
                return 200, {"feedback": self.feedback.list_feedback(
                    source_type=self._query_value(query, "source_type"), identity=identity
                )}
            if path == "/api/pilot/dispositions":
                return 200, {"dispositions": self.feedback.list_dispositions(identity)}
            if path == "/api/pilot/blockers":
                return 200, {"blockers": self.pilot.list_blockers(
                    status=self._query_value(query, "status"), identity=identity
                )}
            if path == "/api/pilot/limitations":
                return 200, {"limitations": self.pilot.list_limitations(identity)}
            if path == "/api/pilot/readiness":
                return 200, self.release.evaluate(identity)
            if path == "/api/pilot/manifests":
                return 200, {"manifests": self.release.list_manifests(identity)}
            if path.startswith("/api/pilot/manifests/"):
                return 200, self.release.get_manifest(
                    self._as_int(path.rsplit("/", 1)[-1], "manifest_id"), identity
                )
            if path == "/api/pilot/packages":
                return 200, {"packages": self.packages.list_packages(identity)}
            if path == "/api/pilot/signature":
                return 200, self.release.signer.status()
            if path == "/api/pilot/audit":
                limit_value = self._as_int(
                    self._query_value(query, "limit") or "200", "limit"
                )
                events = security.audit_events(limit=limit_value)
                return 200, {"events": [
                    item for item in events
                    if str(item.get("action", "")).startswith(("pilot.", "release.", "maintenance."))
                ]}
            raise APIError(404, f"unknown pilot endpoint: {path}")

    def _post_pilot(self, path, body):
        if path.startswith("/api/pilot"):
            permission = self._pilot_permission(path, "POST")
            if not permission:
                raise APIError(404, f"unknown pilot endpoint: {path}")
            identity = self._pilot_identity(
                body=body, query=None, path=path, permission=permission
            )
            if path == "/api/pilot/plans":
                return 201, self.pilot.create_plan(
                    title=body.get("title"), scope=body.get("scope"),
                    release_candidate=body.get("release_candidate"),
                    template=body.get("template", "generic"),
                    description=body.get("description", ""), identity=identity,
                )
            if path.endswith("/runs") and path.startswith("/api/pilot/plans/"):
                plan_id = self._as_int(path.rsplit("/", 2)[-2], "plan_id")
                return 201, self.pilot.start_run(
                    plan_id, environment=body.get("environment") or {}, identity=identity
                )
            if path.startswith("/api/pilot/items/") and path.endswith("/result"):
                item_id = self._as_int(path.rsplit("/", 2)[-2], "item_id")
                return 200, self.pilot.record_result(
                    item_id, status=body.get("status"), observed=body.get("observed", ""),
                    notes=body.get("notes", ""), limitations=body.get("limitations", ""),
                    evidence_ref=body.get("evidence_ref", ""), case_id=body.get("case_id", ""),
                    regression_ref=body.get("regression_ref", ""),
                    environment=body.get("environment") or {},
                    reason=body.get("reason", ""), identity=identity,
                )
            if path.startswith("/api/pilot/runs/") and path.endswith("/evidence"):
                run_id = self._as_int(path.rsplit("/", 2)[-2], "run_id")
                return 201, self.pilot.attach_evidence(
                    run_id, reference=body.get("reference"), sha256=body.get("sha256"),
                    artifact_type=body.get("artifact_type", "reference"),
                    source=body.get("source", "technician"),
                    preview=body.get("preview", ""), item_id=body.get("item_id"),
                    identity=identity,
                )
            if path.startswith("/api/pilot/runs/") and path.endswith("/signoff"):
                run_id = self._as_int(path.rsplit("/", 2)[-2], "run_id")
                return 200, self.pilot.sign_off(
                    run_id, summary=body.get("summary"),
                    unresolved_risks=body.get("unresolved_risks", "none identified"),
                    identity=identity,
                )
            if path == "/api/pilot/feedback":
                return 201, self.feedback.record_feedback(
                    source_type=body.get("source_type", "pilot"),
                    source_id=body.get("source_id"), rating=body.get("rating"),
                    severity=body.get("severity", "medium"), note=body.get("note", ""),
                    case_id=body.get("case_id", ""), identity=identity,
                )
            if path.startswith("/api/pilot/feedback/") and path.endswith("/link"):
                feedback_id = self._as_int(path.rsplit("/", 2)[-2], "feedback_id")
                return 201, self.feedback.link_feedback(
                    feedback_id, disposition=body.get("disposition"),
                    validation_item_id=body.get("validation_item_id"),
                    blocker_id=body.get("blocker_id"), rationale=body.get("rationale", ""),
                    regression_ref=body.get("regression_ref", ""), identity=identity,
                )
            if path == "/api/pilot/blockers":
                return 201, self.pilot.create_blocker(
                    title=body.get("title"), severity=body.get("severity"),
                    rationale=body.get("rationale", ""),
                    source_type=body.get("source_type", "validation"),
                    source_id=body.get("source_id", ""), scope=body.get("scope", ""),
                    identity=identity,
                )
            if path.startswith("/api/pilot/blockers/") and path.endswith("/resolve"):
                blocker_id = self._as_int(path.rsplit("/", 2)[-2], "blocker_id")
                return 200, self.pilot.resolve_blocker(
                    blocker_id, rationale=body.get("rationale", ""),
                    regression_ref=body.get("regression_ref", ""), identity=identity,
                )
            if path.startswith("/api/pilot/blockers/") and path.endswith("/waive"):
                blocker_id = self._as_int(path.rsplit("/", 2)[-2], "blocker_id")
                return 200, self.pilot.waive_blocker(
                    blocker_id, justification=body.get("justification"),
                    scope=body.get("scope"),
                    regression_ref=body.get("regression_ref", ""), identity=identity,
                )
            if path == "/api/pilot/limitations":
                return 201, self.pilot.add_limitation(
                    title=body.get("title"), detail=body.get("detail", ""),
                    evidence_ref=body.get("evidence_ref", ""),
                    status=body.get("status", "open"), identity=identity,
                )
            if path == "/api/pilot/readiness":
                return 200, self.release.evaluate(identity)
            if path == "/api/pilot/manifests":
                return 201, self.release.generate_manifest(
                    body.get("label", "release-candidate"), identity=identity
                )
            if path == "/api/pilot/packages":
                formats = body.get("formats") or list(EXPORT_FORMATS)
                if not isinstance(formats, list):
                    raise APIError(400, "formats must be a list")
                return 201, self.packages.generate(
                    body.get("label", "release-candidate"),
                    formats=formats, identity=identity,
                )
            if path.startswith("/api/pilot/packages/") and path.endswith("/verify"):
                manifest_id = self._as_int(path.rsplit("/", 2)[-2], "manifest_id")
                return 200, self.packages.verify_package(manifest_id, identity=identity)
            raise APIError(404, f"unknown pilot endpoint: {path}")
