"""Controlled repair plan, preflight, execution and verification routes."""

from app.api.errors import APIError


class RepairRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_repair(self, path, query):
        repair = self.repair
        if path == "/api/repair/capabilities":
            return 200, repair.capabilities()
        if path == "/api/repair/plans":
            filters = {}
            repair_id = self._query_value(query, "repair_record_id")
            limit = self._query_value(query, "limit")
            if repair_id:
                filters["repair_record_id"] = self._as_int(repair_id, "repair_record_id")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, repair.list_plans(**filters)
        if path.startswith("/api/repair/plan/"):
            plan_id = self._as_int(path.rsplit("/", 1)[-1], "plan_id")
            data = repair.plan_detail(plan_id)
            if data is None:
                raise APIError(404, f"repair plan {plan_id} was not found")
            return 200, data
        if path.startswith("/api/repair/preflight/"):
            preflight_id = self._as_int(path.rsplit("/", 1)[-1], "preflight_id")
            data = repair.get_preflight(preflight_id)
            if data is None:
                raise APIError(404, f"repair preflight {preflight_id} was not found")
            return 200, data
        if path.startswith("/api/repair/confirmation/"):
            confirmation_id = self._as_int(path.rsplit("/", 1)[-1], "confirmation_id")
            data = repair.get_confirmation(confirmation_id)
            if data is None:
                raise APIError(404, f"repair confirmation {confirmation_id} was not found")
            return 200, data
        if path == "/api/repair/steps":
            plan = self._query_value(query, "plan_id")
            limit = self._query_value(query, "limit")
            return 200, repair.list_steps(
                plan_id=self._as_int(plan, "plan_id") if plan else None,
                limit=self._as_int(limit, "limit") if limit else 100,
            )
        if path == "/api/repair/rollbacks":
            plan = self._query_value(query, "plan_id")
            return 200, repair.list_rollbacks(plan_id=self._as_int(plan, "plan_id") if plan else None)
        if path.startswith("/api/repair/verification/"):
            verification_id = self._as_int(path.rsplit("/", 1)[-1], "verification_id")
            data = repair.get_verification(verification_id)
            if data is None:
                raise APIError(404, f"repair verification {verification_id} was not found")
            return 200, data
        if path == "/api/repair/reports":
            plan = self._query_value(query, "plan_id")
            return 200, repair.list_reports(plan_id=self._as_int(plan, "plan_id") if plan else None)
        if path.startswith("/api/repair/report/"):
            artifact_id = self._as_int(path.rsplit("/", 1)[-1], "artifact_id")
            data = repair.get_report(artifact_id)
            if data is None:
                raise APIError(404, f"repair report {artifact_id} was not found")
            return 200, data
        return None

    def _post_repair(self, path, body):
        repair = self.repair
        if path == "/api/repair/plan":
            actions = body.get("actions")
            if not isinstance(actions, list):
                raise APIError(400, "actions must be a list")
            plan = repair.create_plan(
                repair_record_id=self._as_int(body.get("repair_record_id"), "repair_record_id"),
                diagnostic_session_id=self._as_int(body.get("diagnostic_session_id"), "diagnostic_session_id"),
                serial=body.get("serial"),
                actions=actions,
                firmware_package_id=body.get("firmware_package_id"),
                actor=body.get("actor", "local-technician"),
                notes=body.get("notes"),
            )
            return 201, plan
        if path == "/api/repair/preflight":
            assertions = body.get("assertions") or {}
            if not isinstance(assertions, dict):
                raise APIError(400, "assertions must be an object")
            result = repair.run_preflight(
                plan_id=self._as_int(body.get("plan_id"), "plan_id"),
                serial=body.get("serial"),
                assertions=assertions,
                actor=body.get("actor", "local-technician"),
            )
            return 201, result
        if path == "/api/repair/confirm":
            assertions = body.get("assertions")
            if assertions is not None and not isinstance(assertions, dict):
                raise APIError(400, "assertions must be an object")
            confirmation = repair.record_confirmation(
                plan_id=self._as_int(body.get("plan_id"), "plan_id"),
                confirmation_text=body.get("confirmation_text"),
                preflight_id=body.get("preflight_id"),
                actor=body.get("actor", "local-technician"),
                warnings_acknowledged=bool(body.get("warnings_acknowledged", False)),
                assertions=assertions,
                notes=body.get("notes"),
            )
            return 201, confirmation
        if path == "/api/repair/execute":
            detail = repair.execute_plan(
                plan_id=self._as_int(body.get("plan_id"), "plan_id"),
                confirmation_id=self._as_int(body.get("confirmation_id"), "confirmation_id"),
                serial=body.get("serial"),
                actor=body.get("actor", "local-technician"),
            )
            return 200, detail
        if path == "/api/repair/rollback":
            rollback = repair.attempt_rollback(
                step_id=self._as_int(body.get("step_id"), "step_id"),
                confirmation_id=self._as_int(body.get("confirmation_id"), "confirmation_id"),
                serial=body.get("serial"),
                actor=body.get("actor", "local-technician"),
                reason=body.get("reason", "Manual rollback requested by technician."),
            )
            return 201, rollback
        if path == "/api/repair/verify":
            verification = repair.verify_plan(
                plan_id=self._as_int(body.get("plan_id"), "plan_id"),
                after_session_id=self._as_int(body.get("after_session_id"), "after_session_id"),
                actor=body.get("actor", "local-technician"),
            )
            return 201, verification
        if path == "/api/repair/report":
            artifact = repair.export_report(
                plan_id=self._as_int(body.get("plan_id"), "plan_id"),
                report_format=body.get("format", "html"),
                actor=body.get("actor", "local-technician"),
            )
            return 201, artifact
        return None
