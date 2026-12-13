"""Firmware, dashboard, health, audit and import routes."""

from app import __version__
from app.api.errors import APIError
from app.core.audit import AuditService
from app.models.firmware import SourceClassification
from app.services.firmware.schemas import DeviceContext


class CoreRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_core(self, path, query):
        workspace = self.workspace
        if path == "/":
            return 200, {
                "name": "Penrose Mobile Service Lab API",
                "version": __version__,
                "endpoints": [
                    "GET /", "GET /ui", "GET /health", "GET /api/overview", "GET /api/firmware",
                    "GET /api/firmware/{id}", "GET /api/audit",
                    "GET /api/dashboard", "GET /api/dashboard/kpis", "GET /api/dashboard/device",
                    "GET /api/dashboard/firmware-analytics", "GET /api/dashboard/activity",
                    "GET /api/dashboard/health", "GET /api/dashboard/firmware",
                    "GET /api/dashboard/performance", "GET /api/dashboard/diagnostic-summary",
                    "GET /api/intelligence/status", "POST /api/intelligence/chat",
                    "GET /api/connectivity", "GET /api/connectivity/transports",
                    "GET /api/connectivity/devices", "GET /api/connectivity/settings",
                    "GET /api/connectivity/usb", "GET /api/connectivity/toolchain",
                    "GET /api/connectivity/apple",
                    "GET /api/connectivity/audit", "GET /api/connectivity/report",
                    "POST /api/connectivity/device-diagnostics",
                    "POST /api/connectivity/verification",
                    "POST /api/connectivity/refresh", "POST /api/connectivity/mdns",
                    "POST /api/connectivity/connect", "POST /api/connectivity/disconnect",
                    "POST /api/connectivity/tcpip", "POST /api/connectivity/pair",
                    "POST /api/connectivity/settings",
                    "POST /api/connectivity/wireless/discover",
                    "POST /api/connectivity/wireless/pair",
                    "POST /api/connectivity/wireless/connect",
                    "POST /api/connectivity/wireless/handover",
                    "GET /api/connectivity/remote",
                    "GET /api/connectivity/remote/progress",
                    "POST /api/connectivity/remote/connect",
                    "POST /api/connectivity/remote/pair",
                    "GET /api/mirror", "GET /api/mirror/frame?serial={serial}",
                    "POST /api/mirror/input",
                    "GET /api/pilot", "GET /api/pilot/capabilities",
                    "GET /api/pilot/plans", "GET /api/pilot/plans/{id}",
                    "GET /api/pilot/runs", "GET /api/pilot/runs/{id}",
                    "GET /api/pilot/items", "GET /api/pilot/feedback",
                    "GET /api/pilot/dispositions", "GET /api/pilot/blockers",
                    "GET /api/pilot/limitations", "GET /api/pilot/readiness",
                    "GET /api/pilot/manifests", "GET /api/pilot/manifests/{id}",
                    "GET /api/pilot/packages", "GET /api/pilot/audit",
                    "POST /api/pilot/plans", "POST /api/pilot/plans/{id}/runs",
                    "POST /api/pilot/items/{id}/result",
                    "POST /api/pilot/runs/{id}/evidence",
                    "POST /api/pilot/runs/{id}/signoff",
                    "POST /api/pilot/feedback", "POST /api/pilot/feedback/{id}/link",
                    "POST /api/pilot/blockers", "POST /api/pilot/blockers/{id}/resolve",
                    "POST /api/pilot/blockers/{id}/waive", "POST /api/pilot/limitations",
                    "POST /api/pilot/readiness", "POST /api/pilot/manifests",
                    "POST /api/pilot/packages", "POST /api/pilot/packages/{id}/verify",
                    "GET /api/pilot/signature",
                    "GET /api/maintenance", "GET /api/maintenance/jobs/{id}/history",
                    "POST /api/maintenance/jobs", "POST /api/maintenance/jobs/{id}/enable",
                    "POST /api/maintenance/jobs/{id}/disable", "POST /api/maintenance/jobs/{id}/run",
                    "POST /api/maintenance/jobs/{id}/preview",
                    "GET /api/registrations", "GET /api/registrations/stats",
                    "GET /api/tracking/carriers", "GET /api/tracking/devices", "GET /api/tracking/carrier-requests",
                    "POST /api/tracking/devices", "POST /api/tracking/devices/{id}/status",
                    "POST /api/tracking/carrier-requests", "POST /api/tracking/carrier-requests/{id}/operator-update",
                    "GET /api/registrations/capabilities",
                    "POST /api/registrations",
                    "POST /api/registrations/{id}/verify",
                    "POST /api/registrations/{id}/archive",
                    "POST /api/import", "POST /api/compare",
                    "GET /api/diagnostics/devices", "GET /api/diagnostics/modules",
                    "GET /api/diagnostics/settings", "GET /api/diagnostics/sessions",
                    "GET /api/diagnostics/session/{id}", "GET /api/diagnostics/repair-records",
                    "GET /api/diagnostics/instruments", "GET /api/diagnostics/instrument-capabilities",
                    "GET /api/diagnostics/reports",
                    "GET /dead-phone", "POST /api/diagnostics/dead-phone-assessment", "GET /api/diagnostics/dead-phone-usb-scan",
                    "GET /api/diagnostics/dead-phone-raw-usb-scan",
                    "POST /api/diagnostics/session", "POST /api/diagnostics/cancel",
                    "POST /api/diagnostics/report", "POST /api/diagnostics/settings",
                    "POST /api/diagnostics/repair-record",
                    "POST /api/diagnostics/session/{id}/observation",
                    "POST /api/diagnostics/session/{id}/link",
                    "GET /api/repair/capabilities", "GET /api/repair/plans",
                    "GET /api/repair/plan/{id}", "GET /api/repair/preflight/{id}",
                    "GET /api/repair/confirmation/{id}", "GET /api/repair/steps",
                    "GET /api/repair/rollbacks", "GET /api/repair/verification/{id}",
                    "GET /api/repair/reports", "GET /api/repair/report/{id}",
                    "POST /api/repair/plan", "POST /api/repair/preflight",
                    "POST /api/repair/confirm", "POST /api/repair/execute",
                    "POST /api/repair/rollback", "POST /api/repair/verify",
                    "POST /api/repair/report",
                    "GET /api/quality/capabilities", "GET /api/quality/qa/queue",
                    "GET /api/quality/qa/reviews", "GET /api/quality/qa/review/{id}",
                    "GET /api/quality/defects", "GET /api/quality/cases",
                    "GET /api/quality/case/{id}", "GET /api/quality/case/{id}/similar",
                    "GET /api/quality/compliance/completeness/{repair_record_id}",
                    "GET /api/quality/compliance/timeline/{repair_record_id}",
                    "GET /api/quality/compliance/exports", "GET /api/quality/analytics",
                    "GET /api/quality/audit/verify",
                    "POST /api/quality/qa/review", "POST /api/quality/qa/review/{id}/start",
                    "POST /api/quality/qa/review/{id}/item", "POST /api/quality/qa/review/{id}/signoff",
                    "POST /api/quality/qa/review/{id}/defect", "POST /api/quality/qa/review/{id}/reopen",
                    "POST /api/quality/qa/review/{id}/override", "POST /api/quality/qa/review/{id}/report",
                    "POST /api/quality/qa/defect/{id}/resolve",
                    "POST /api/quality/case/index", "POST /api/quality/case/{id}/feedback",
                    "POST /api/quality/compliance/export", "POST /api/quality/analytics/drilldown",
                    "GET /api/security/capabilities", "GET /api/auth/status",
                    "GET /api/auth/permissions",
                    "POST /api/auth/bootstrap", "POST /api/auth/login",
                    "POST /api/auth/logout", "POST /api/auth/password",
                    "GET /api/admin/capabilities", "GET /api/admin/users",
                    "GET /api/admin/roles", "GET /api/admin/settings",
                    "GET /api/admin/secrets", "GET /api/admin/health", "GET /api/admin/audit",
                    "GET /api/admin/audit/verify", "GET /api/admin/backups",
                    "POST /api/admin/users", "POST /api/admin/users/{id}/role",
                    "POST /api/admin/users/{id}/status",
                    "POST /api/admin/users/{id}/reset-password",
                    "POST /api/admin/roles/{role}/permission",
                    "POST /api/admin/settings", "POST /api/admin/support-bundle",
                    "POST /api/admin/backups", "POST /api/admin/backups/{id}/validate",
                    "POST /api/admin/backups/{id}/restore",
                ],
                "safety": (
                    "Read-only analysis by default. Controlled repair actions require preflight, "
                    "typed confirmation and an explicit environment opt-in; no lock or protection bypass. "
                    "Phase 10 QA, compliance and analytics are read-only and evidence-based. "
                    "Phase 11 RBAC is enforced server-side after admin bootstrap; backups and restores "
                    "are explicit and audited. Connectivity actions are explicit, rate limited and "
                    "audited; Bluetooth is reported unsupported. IMEI registration is owner-bound and stores keyed digests only; "
                    "carrier network location requires authorized operator cooperation. No firmware modification is implemented."
                ),
            }
        if path == "/health":
            return 200, {"status": "ok", "service": "penrose-mobile-service-lab", "version": __version__}
        if path.startswith("/api/dashboard"):
            return 200, self._dashboard_response(path, query)
        if path == "/api/overview":
            return 200, workspace.overview()
        if path == "/api/firmware":
            filters = {}
            for key in ("search", "manufacturer", "android_version", "region", "package_format"):
                value = self._query_value(query, key)
                if value:
                    filters[key] = value
            limit = self._query_value(query, "limit")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, workspace.search(**filters)
        if path.startswith("/api/firmware/"):
            package_id = self._as_int(path.rsplit("/", 1)[-1], "package_id")
            data = workspace.inspect(package_id)
            if data is None:
                raise APIError(404, f"firmware package {package_id} was not found")
            return 200, data
        if path == "/api/audit":
            limit = self._query_value(query, "limit")
            limit_value = self._as_int(limit, "limit") if limit else 50
            return 200, AuditService(workspace.db_path).recent(limit_value)
        return None

    def _post_import(self, path, body):
        workspace = self.workspace
        if path == "/api/import":
            source_path = body.get("path") or body.get("source_path")
            if not isinstance(source_path, str) or not source_path.strip():
                raise APIError(400, "path is required")
            classification_value = str(body.get("source_classification") or "unknown").lower()
            try:
                classification = SourceClassification(classification_value)
            except ValueError as exc:
                raise APIError(400, f"unknown source_classification: {classification_value}") from exc
            save = body.get("save", True)
            if not isinstance(save, bool):
                raise APIError(400, "save must be a boolean")
            report = workspace.import_file(
                source_path,
                source_url=body.get("source_url"),
                source_classification=classification,
                expected_sha256=body.get("expected_sha256"),
                notes=body.get("notes"),
                save=save,
            )
            return 201, report.to_dict()

        if path == "/api/compare":
            package_id = self._as_int(body.get("package_id"), "package_id")
            device_data = body.get("device_report") or body.get("device")
            if not isinstance(device_data, dict):
                raise APIError(400, "device_report or device object is required")
            assessment = workspace.compare(DeviceContext.from_dict(device_data), package_id)
            if assessment is None:
                raise APIError(404, f"firmware package {package_id} was not found")
            return 200, assessment.to_dict()
        return None
