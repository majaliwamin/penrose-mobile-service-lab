"""Local JSON API exposing firmware, diagnostic, repair, quality and admin workspaces.

The server binds to loopback by default. Diagnostics, firmware analysis,
Phase 10 QA/compliance analytics and Phase 11 administration are read-only with
respect to devices. Repair execution is disabled unless explicitly opted in at
process start and is limited to named, preflight-gated, confirmation-bound
operations. Phase 11 adds local authentication, RBAC and explicit audited
backup/restore. No bootloader, FRP, MDM, ownership bypass or IMEI tracking is
supported.
"""

import argparse
import json
import os
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import __version__
from app.core.audit import AuditService
from app.core.logging import get_logger
from app.models.firmware import SourceClassification
from app.services.dashboard import DashboardService
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.firmware.schemas import DeviceContext
from app.services.firmware.workspace import FirmwareWorkspaceService
from app.services.quality import QualityWorkspaceService
from app.services.repair import RepairWorkspaceService
from app.services.security import SecurityWorkspaceService

MAX_BODY_BYTES = 1024 * 1024
UI_INDEX = Path(__file__).with_name("static") / "index.html"
_log = get_logger("api")


class APIError(Exception):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status
        self.message = message


class FirmwareAPIHandler(BaseHTTPRequestHandler):
    server_version = f"PenroseFirmwareAPI/{__version__}"
    protocol_version = "HTTP/1.1"

    @property
    def workspace(self):
        return self.server.workspace

    @property
    def diagnostics(self):
        return self.server.diagnostics

    @property
    def repair(self):
        return self.server.repair

    @property
    def quality(self):
        return self.server.quality

    @property
    def security(self):
        return self.server.security

    @property
    def dashboard(self):
        return self.server.dashboard

    def log_message(self, fmt, *args):
        _log.info("http %s - %s", self.address_string(), fmt % args)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def _handle(self, method):
        parsed = urlparse(self.path)
        path = parsed.path.rstrip("/") or "/"
        query = parse_qs(parsed.query)
        try:
            if method == "GET" and (path == "/ui" or (path == "/" and self._wants_html())):
                try:
                    html = UI_INDEX.read_text(encoding="utf-8")
                except OSError as exc:
                    raise APIError(500, "web UI is unavailable") from exc
                self._send_html(html)
                return
            if method == "GET":
                status, payload = self._get(path, query)
            else:
                status, payload = self._post(path, self._read_json())
        except APIError as exc:
            status, payload = exc.status, {"error": exc.message}
        except PermissionError as exc:
            status, payload = 403, {"error": str(exc)}
        except ValueError as exc:
            status, payload = 400, {"error": str(exc)}
        except Exception as exc:  # noqa: BLE001 - API clients must always receive JSON
            _log.exception("unhandled API failure")
            status, payload = 500, {"error": f"{type(exc).__name__}: {exc}"}
        self._send_json(status, payload)

    def _request_token(self, body=None, query=None):
        authorization = self.headers.get("Authorization", "")
        if authorization.lower().startswith("bearer "):
            return authorization[7:].strip()
        header = self.headers.get("X-Session-Token")
        if header:
            return header.strip()
        # A JSON "token" field is intentionally NOT treated as a session token:
        # Phase 8 diagnostics uses that field as a cancellation token. Session
        # tokens are supplied only via the header (or an explicit query value).
        return self._query_value(query or {}, "token")

    def _identity(self, *, body=None, query=None, permission=None,
                  legacy_enforce=False):
        """Resolve the caller; authenticated roles override request-body roles."""
        identity = self.security.resolve(
            token=self._request_token(body, query),
            role=(body or {}).get("role") or self._query_value(query or {}, "role"),
            actor=(body or {}).get("actor") or self._query_value(query or {}, "actor"),
        )
        if identity["auth_mode"] == "legacy_local":
            if legacy_enforce and identity["role"] != "administrator":
                raise PermissionError(
                    "administrator role is required before local user bootstrap"
                )
        elif permission:
            self.security.rbac.require(identity["role"], permission)
        return identity

    @staticmethod
    def _permission_for_post(path):
        if path in {"/api/import", "/api/compare"}:
            return "firmware.manage"
        if path.startswith("/api/diagnostics/"):
            return "diagnostics.run"
        if path.startswith("/api/repair/"):
            return "repair.workflow"
        return None

    @staticmethod
    def _dashboard_days(query, key="days", default=30):
        value = FirmwareAPIHandler._query_value(query, key)
        if not value:
            return default
        days = FirmwareAPIHandler._as_int(value, key)
        if days not in (7, 30, 90, 0):
            raise ValueError(f"{key} must be one of 7, 30, 90 or 0")
        return days

    def _dashboard_response(self, path, query):
        """Validate and dispatch read-only dashboard aggregation requests."""
        self._identity(query=query, permission="analytics.view")
        dashboard = self.dashboard
        if path == "/api/dashboard":
            page = self._as_int(self._query_value(query, "page") or "1", "page")
            page_size = self._as_int(self._query_value(query, "page_size") or "5", "page_size")
            return dashboard.snapshot(
                analytics_days=self._dashboard_days(query, "days"),
                performance_days=self._dashboard_days(query, "performance_days"),
                diagnostic_days=self._dashboard_days(query, "diagnostic_days"),
                activity_limit=self._as_int(self._query_value(query, "limit") or "8", "limit"),
                table_page=page,
                table_size=page_size,
                table_sort=self._query_value(query, "sort_by") or "imported_at",
                table_order=(self._query_value(query, "order") or "desc").lower() != "asc",
            )
        if path == "/api/dashboard/kpis":
            return dashboard.kpis()
        if path == "/api/dashboard/device":
            return dashboard.device_status()
        if path == "/api/dashboard/firmware-analytics":
            return dashboard.firmware_analytics(self._dashboard_days(query))
        if path == "/api/dashboard/activity":
            limit = self._as_int(self._query_value(query, "limit") or "8", "limit")
            return dashboard.activity(limit)
        if path == "/api/dashboard/health":
            return dashboard.health()
        if path == "/api/dashboard/firmware":
            page = self._as_int(self._query_value(query, "page") or "1", "page")
            page_size = self._as_int(self._query_value(query, "page_size") or "5", "page_size")
            return dashboard.firmware_table(
                search=self._query_value(query, "search") or "",
                manufacturer=self._query_value(query, "manufacturer") or "",
                android_version=self._query_value(query, "android_version") or "",
                page=page,
                page_size=page_size,
                sort_by=self._query_value(query, "sort_by") or "imported_at",
                descending=(self._query_value(query, "order") or "desc").lower() != "asc",
            )
        if path == "/api/dashboard/performance":
            return dashboard.performance(self._dashboard_days(query))
        if path == "/api/dashboard/diagnostic-summary":
            return dashboard.diagnostic_summary(self._dashboard_days(query))
        raise APIError(404, f"unknown dashboard endpoint: {path}")

    def _get(self, path, query):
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
                    "POST /api/import", "POST /api/compare",
                    "GET /api/diagnostics/devices", "GET /api/diagnostics/modules",
                    "GET /api/diagnostics/settings", "GET /api/diagnostics/sessions",
                    "GET /api/diagnostics/session/{id}", "GET /api/diagnostics/repair-records",
                    "GET /api/diagnostics/instruments", "GET /api/diagnostics/reports",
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
                    "are explicit and audited. No IMEI tracking or device modification is implemented."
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

        security = self.security
        if path == "/api/security/capabilities":
            return 200, security.capabilities()
        if path == "/api/auth/status":
            return 200, security.auth_status()
        if path == "/api/auth/permissions":
            return 200, security.permissions(
                token=self._request_token(query=query),
                role=self._query_value(query, "role"),
                actor=self._query_value(query, "actor"),
            )
        if path == "/api/admin/capabilities":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.capabilities()
        if path == "/api/admin/users":
            self._identity(query=query, permission="user.view", legacy_enforce=True)
            return 200, security.list_users()
        if path == "/api/admin/roles":
            self._identity(query=query, permission="user.view", legacy_enforce=True)
            return 200, security.list_roles()
        if path == "/api/admin/settings":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.list_settings()
        if path == "/api/admin/secrets":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.secret_status()
        if path == "/api/admin/health":
            self._identity(query=query, permission="settings.view", legacy_enforce=True)
            return 200, security.health()
        if path == "/api/admin/audit":
            self._identity(query=query, permission="audit.view", legacy_enforce=True)
            limit = self._query_value(query, "limit")
            return 200, security.audit_events(
                action=self._query_value(query, "action"),
                outcome=self._query_value(query, "outcome"),
                actor=self._query_value(query, "actor"),
                limit=self._as_int(limit, "limit") if limit else 200,
            )
        if path == "/api/admin/audit/verify":
            self._identity(query=query, permission="audit.view", legacy_enforce=True)
            return 200, security.verify_audit()
        if path == "/api/admin/backups":
            self._identity(query=query, permission="backup.view", legacy_enforce=True)
            return 200, security.list_backups()

        diagnostics = self.diagnostics
        if path == "/api/diagnostics/devices":
            return 200, diagnostics.list_devices()
        if path == "/api/diagnostics/modules":
            return 200, diagnostics.list_modules()
        if path == "/api/diagnostics/settings":
            return 200, diagnostics.settings()
        if path == "/api/diagnostics/sessions":
            filters = {}
            device = self._query_value(query, "device")
            repair = self._query_value(query, "repair_record_id")
            limit = self._query_value(query, "limit")
            if device:
                filters["device_serial_masked"] = device
            if repair:
                filters["repair_record_id"] = self._as_int(repair, "repair_record_id")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, diagnostics.list_sessions(**filters)
        if path.startswith("/api/diagnostics/session/"):
            session_id = self._as_int(path.rsplit("/", 1)[-1], "session_id")
            data = diagnostics.get_session(session_id)
            if data is None:
                raise APIError(404, f"diagnostic session {session_id} was not found")
            return 200, data
        if path == "/api/diagnostics/repair-records":
            limit = self._query_value(query, "limit")
            return 200, diagnostics.list_repair_records(self._as_int(limit, "limit") if limit else 50)
        if path == "/api/diagnostics/instruments":
            return 200, diagnostics.instruments()
        if path == "/api/diagnostics/reports":
            filters = {}
            session = self._query_value(query, "session_id")
            limit = self._query_value(query, "limit")
            if session:
                filters["session_id"] = self._as_int(session, "session_id")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, diagnostics.list_reports(**filters)
        if path.startswith("/api/diagnostics/report/"):
            artifact_id = self._as_int(path.rsplit("/", 1)[-1], "artifact_id")
            artifact = diagnostics.get_report(artifact_id)
            if artifact is None:
                raise APIError(404, f"report artifact {artifact_id} was not found")
            return 200, artifact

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

        quality = self.quality
        if path == "/api/quality/capabilities":
            return 200, quality.capabilities()
        if path == "/api/quality/qa/queue":
            return 200, quality.qa_queue(
                limit=self._as_int(self._query_value(query, "limit"), "limit")
                if self._query_value(query, "limit") else 50,
                include_completed=str(self._query_value(query, "include_completed")).lower() == "true",
            )
        if path == "/api/quality/qa/reviews":
            filters = {}
            record = self._query_value(query, "repair_record_id")
            if record:
                filters["repair_record_id"] = self._as_int(record, "repair_record_id")
            status = self._query_value(query, "status")
            if status:
                filters["status"] = status
            limit = self._query_value(query, "limit")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, quality.list_reviews(**filters)
        if path.startswith("/api/quality/qa/review/"):
            review_id = self._as_int(path.rsplit("/", 1)[-1], "review_id")
            data = quality.get_review(review_id)
            if data is None:
                raise APIError(404, f"QA review {review_id} was not found")
            return 200, data
        if path == "/api/quality/defects":
            filters = {}
            record = self._query_value(query, "repair_record_id")
            if record:
                filters["repair_record_id"] = self._as_int(record, "repair_record_id")
            status = self._query_value(query, "status")
            if status:
                filters["status"] = status
            return 200, quality.list_defects(**filters)
        if path == "/api/quality/cases":
            filters = {}
            for key in ("device", "category", "symptom", "finding", "action",
                        "outcome", "qa_status", "date_from", "date_to"):
                value = self._query_value(query, key)
                if value:
                    filters[key] = value
            limit = self._query_value(query, "limit")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, quality.search_cases(**filters)
        if path.startswith("/api/quality/case/"):
            tail = path[len("/api/quality/case/"):]
            if tail.endswith("/similar"):
                case_id = self._as_int(tail.rsplit("/", 1)[0], "case_id")
                data = quality.similar_cases(case_id)
                if data is None:
                    raise APIError(404, f"case {case_id} was not found")
                return 200, data
            case_id = self._as_int(tail, "case_id")
            data = quality.get_case(case_id)
            if data is None:
                raise APIError(404, f"case {case_id} was not found")
            return 200, data
        if path.startswith("/api/quality/compliance/completeness/"):
            record_id = self._as_int(path.rsplit("/", 1)[-1], "repair_record_id")
            data = quality.completeness(record_id)
            if data is None:
                raise APIError(404, f"repair record {record_id} was not found")
            return 200, data
        if path.startswith("/api/quality/compliance/timeline/"):
            record_id = self._as_int(path.rsplit("/", 1)[-1], "repair_record_id")
            data = quality.audit_timeline(record_id)
            if data is None:
                raise APIError(404, f"repair record {record_id} was not found")
            return 200, data
        if path == "/api/quality/compliance/exports":
            return 200, quality.list_exports(
                limit=self._as_int(self._query_value(query, "limit"), "limit")
                if self._query_value(query, "limit") else 50,
            )
        if path == "/api/quality/analytics":
            filters = {}
            for key in ("date_from", "date_to", "device", "category", "outcome", "qa_status"):
                value = self._query_value(query, key)
                if value:
                    filters[key] = value
            return 200, quality.metrics(**filters)
        if path == "/api/quality/audit/verify":
            return 200, quality.verify_audit_chain()
        raise APIError(404, f"unknown endpoint: {path}")

    def _post(self, path, body):
        workspace = self.workspace
        permission = self._permission_for_post(path)
        if permission:
            self._identity(body=body, permission=permission)

        security = self.security
        if path == "/api/auth/bootstrap":
            return 201, security.bootstrap_admin(
                username=body.get("username"),
                password=body.get("password"),
                display_name=body.get("display_name", "Local Administrator"),
                actor=body.get("actor", "local-user"),
            )
        if path == "/api/auth/login":
            return 200, security.login(body.get("username"), body.get("password"))
        if path == "/api/auth/logout":
            identity = self._identity(body=body)
            token = self._request_token(body)
            return 200, security.logout(
                token, actor=identity["actor"], role=identity["role"]
            )
        if path == "/api/auth/password":
            identity = self._identity(body=body)
            return 200, security.change_password(
                self._request_token(body),
                body.get("current_password"),
                body.get("new_password"),
            )
        if path == "/api/admin/users":
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            return 201, security.create_user(
                username=body.get("username"),
                password=body.get("password"),
                role=body.get("role", "technician"),
                display_name=body.get("display_name", ""),
                actor=identity["actor"],
                actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/role"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.set_user_role(
                user_id, body.get("new_role"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/status"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.set_user_active(
                user_id,
                is_active=self._as_bool(body.get("is_active"), "is_active"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/users/") and path.endswith("/reset-password"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            user_id = self._as_int(path.rsplit("/", 2)[-2], "user_id")
            return 200, security.reset_user_password(
                user_id, body.get("new_password"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/roles/") and path.endswith("/permission"):
            identity = self._identity(
                body=body, permission="user.manage", legacy_enforce=True
            )
            role = path.rsplit("/", 2)[-2]
            return 200, security.set_role_permission(
                role, body.get("permission"),
                enabled=self._as_bool(body.get("enabled"), "enabled"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path == "/api/admin/settings":
            identity = self._identity(
                body=body, permission="settings.write", legacy_enforce=True
            )
            return 200, security.set_setting(
                body.get("key"), body.get("value"),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path == "/api/admin/support-bundle":
            identity = self._identity(
                body=body, permission="support.bundle", legacy_enforce=True
            )
            return 201, security.support_bundle(
                actor=identity["actor"], actor_role=identity["role"]
            )
        if path == "/api/admin/backups":
            identity = self._identity(
                body=body, permission="backup.create", legacy_enforce=True
            )
            return 201, security.create_backup(
                label=body.get("label", ""),
                actor=identity["actor"], actor_role=identity["role"],
            )
        if path.startswith("/api/admin/backups/") and path.endswith("/validate"):
            identity = self._identity(
                body=body, permission="backup.validate", legacy_enforce=True
            )
            backup_id = self._as_int(path.rsplit("/", 2)[-2], "backup_id")
            return 200, security.validate_backup(
                backup_id, actor=identity["actor"], actor_role=identity["role"]
            )
        if path.startswith("/api/admin/backups/") and path.endswith("/restore"):
            identity = self._identity(
                body=body, permission="backup.restore", legacy_enforce=True
            )
            backup_id = self._as_int(path.rsplit("/", 2)[-2], "backup_id")
            return 200, security.restore_backup(
                backup_id,
                confirm=self._as_bool(body.get("confirm", False), "confirm"),
                actor=identity["actor"], actor_role=identity["role"],
            )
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

        diagnostics = self.diagnostics
        if path == "/api/diagnostics/cancel":
            return 200, diagnostics.cancel(body.get("token"))
        if path == "/api/diagnostics/session":
            data = diagnostics.run_session(
                serial=body.get("serial"),
                modules=body.get("modules"),
                repair_record_id=body.get("repair_record_id"),
                observations=body.get("observations"),
                audio_consent=body.get("audio_consent", False),
                audio_consent_reference=body.get("audio_consent_reference"),
                include_logs=body.get("include_logs", True),
                cancel_token=body.get("cancel_token"),
            )
            return 201, data
        if path.startswith("/api/diagnostics/session/") and path.endswith("/link"):
            session_id = self._as_int(path.rsplit("/", 2)[-2], "session_id")
            repair_record_id = self._as_int(body.get("repair_record_id"), "repair_record_id")
            return 200, diagnostics.link_session(session_id, repair_record_id)
        if path.startswith("/api/diagnostics/session/") and path.endswith("/observation"):
            session_id = self._as_int(path.rsplit("/", 2)[-2], "session_id")
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise APIError(400, "text is required")
            observation = diagnostics.add_observation(
                session_id, text, kind=body.get("kind", "observation"),
                author=body.get("author", "local-technician"),
            )
            return 201, observation
        if path == "/api/diagnostics/repair-record":
            record = diagnostics.create_repair_record(
                body.get("reference"), device_identifier=body.get("device_identifier"), notes=body.get("notes")
            )
            return 201, record
        if path == "/api/diagnostics/settings":
            return 200, diagnostics.update_settings(body.get("values", body))
        if path == "/api/diagnostics/report":
            session_id = self._as_int(body.get("session_id"), "session_id")
            artifact = diagnostics.export_report(
                session_id,
                report_format=body.get("format", "html"),
                repair_record_id=body.get("repair_record_id"),
            )
            return 201, artifact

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

        quality = self.quality
        if path.startswith("/api/quality/"):
            identity = self.security.phase10_identity(
                token=self._request_token(body),
                role=body.get("role"),
                actor=body.get("actor"),
            )
            body = dict(body)
            body["role"] = identity["phase10_role"]
            body["actor"] = identity["actor"]
        if path == "/api/quality/qa/review":
            result = quality.create_review(
                repair_record_id=self._as_int(body.get("repair_record_id"), "repair_record_id"),
                plan_id=body.get("plan_id"),
                verification_id=body.get("verification_id"),
                notes=body.get("notes"),
                manual_selection=bool(body.get("manual_selection", False)),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
            return 201, result
        if path.startswith("/api/quality/qa/review/"):
            tail = path[len("/api/quality/qa/review/"):]
            parts = tail.split("/")
            review_id = self._as_int(parts[0], "review_id")
            action = parts[1] if len(parts) > 1 else ""
            if action == "start":
                return 200, quality.start_review(
                    review_id, actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "item":
                item_id = self._as_int(body.get("item_id"), "item_id")
                return 200, quality.update_checklist_item(
                    review_id, item_id, status=body.get("status"),
                    evidence_ref=body.get("evidence_ref"), notes=body.get("notes"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "signoff":
                return 200, quality.signoff(
                    review_id, decision=body.get("decision"),
                    justification=body.get("justification"),
                    evidence_ref=body.get("evidence_ref"),
                    defect=body.get("defect"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "defect":
                return 201, quality.create_defect(
                    review_id, reason=body.get("reason"), severity=body.get("severity"),
                    corrective_action=body.get("corrective_action"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "reopen":
                return 200, quality.reopen(
                    review_id, reason=body.get("reason"), severity=body.get("severity"),
                    corrective_action=body.get("corrective_action"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-technician"),
                    role=body.get("role", "qa_reviewer"),
                )
            if action == "override":
                return 200, quality.override(
                    review_id, new_status=body.get("new_status"),
                    justification=body.get("justification"),
                    evidence_ref=body.get("evidence_ref"),
                    actor=body.get("actor", "local-user"),
                    role=body.get("role", "qa_lead"),
                )
            if action == "report":
                return 201, quality.qa_report(
                    review_id, report_format=body.get("format", "html"),
                    role=body.get("role", "qa_lead"),
                    actor=body.get("actor", "local-user"),
                )
            raise APIError(404, f"unknown QA review action: {action}")
        if path.startswith("/api/quality/qa/defect/") and path.endswith("/resolve"):
            defect_id = self._as_int(path.rsplit("/", 2)[-2], "defect_id")
            return 200, quality.resolve_defect(
                defect_id, actor=body.get("actor", "local-technician"),
                role=body.get("role", "qa_reviewer"), note=body.get("note"),
            )
        if path == "/api/quality/case/index":
            return 201, quality.index_case(
                self._as_int(body.get("repair_record_id"), "repair_record_id"),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
        if path.startswith("/api/quality/case/") and path.endswith("/feedback"):
            case_id = self._as_int(path.rsplit("/", 2)[-2], "case_id")
            return 201, quality.record_feedback(
                case_id,
                source_case_id=self._as_int(body.get("source_case_id"), "source_case_id"),
                rating=body.get("rating"), note=body.get("note"),
                actor=body.get("actor", "local-technician"),
                role=body.get("role", "technician"),
            )
        if path == "/api/quality/compliance/export":
            return 201, quality.export_package(
                scope_type=body.get("scope_type"),
                scope_value=body.get("scope_value"),
                formats=body.get("formats"),
                actor=body.get("actor", "local-user"),
                role=body.get("role", "compliance"),
                redaction_acknowledged=bool(body.get("redaction_acknowledged", False)),
                date_from=body.get("date_from"),
                date_to=body.get("date_to"),
            )
        if path == "/api/quality/analytics/drilldown":
            return 200, quality.drilldown(
                body.get("metric_key"), role=body.get("role", "qa_lead"),
                limit=self._as_int(body.get("limit"), "limit") if body.get("limit") else 25,
                value=body.get("value"), date_from=body.get("date_from"),
                date_to=body.get("date_to"), device=body.get("device"),
                category=body.get("category"), outcome=body.get("outcome"),
                qa_status=body.get("qa_status"),
            )

        raise APIError(404, f"unknown endpoint: {path}")

    def _read_json(self):
        header = self.headers.get("Content-Length")
        if not header:
            return {}
        try:
            length = int(header)
        except ValueError as exc:
            raise APIError(400, "invalid Content-Length") from exc
        if length < 0:
            raise APIError(400, "invalid Content-Length")
        if length > MAX_BODY_BYTES:
            raise APIError(413, f"request body exceeds {MAX_BODY_BYTES} bytes")
        raw = self.rfile.read(length)
        if not raw:
            return {}
        try:
            value = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise APIError(400, "request body is not valid JSON") from exc
        if not isinstance(value, dict):
            raise APIError(400, "request body must be a JSON object")
        return value

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _wants_html(self):
        return "text/html" in self.headers.get("Accept", "").lower()

    def _send_html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    @staticmethod
    def _query_value(query, name):
        values = query.get(name)
        return values[0] if values else None

    @staticmethod
    def _as_bool(value, label):
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.strip().lower() in {"1", "true", "yes", "on"}:
            return True
        if isinstance(value, str) and value.strip().lower() in {"0", "false", "no", "off", ""}:
            return False
        raise APIError(400, f"{label} must be a boolean")

    @staticmethod
    def _as_int(value, label):
        try:
            result = int(value)
        except (TypeError, ValueError) as exc:
            raise APIError(400, f"{label} must be an integer") from exc
        if result < 1:
            raise APIError(400, f"{label} must be positive")
        return result


class FirmwareAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, workspace, diagnostics, repair, quality, security,
                 dashboard=None):
        self.workspace = workspace
        self.diagnostics = diagnostics
        self.repair = repair
        self.quality = quality
        self.security = security
        self.dashboard = dashboard or DashboardService(
            db_path=getattr(workspace, "db_path", None),
            diagnostics=diagnostics,
            security=security,
        )
        super().__init__(address, FirmwareAPIHandler)


def build_server(host="127.0.0.1", port=8765, db_path=None, diagnostics=None,
                 repair=None, quality=None, security=None, dashboard=None):
    workspace = FirmwareWorkspaceService(db_path)
    diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
    repair = repair or RepairWorkspaceService(
        db_path, diagnostics=diagnostics, firmware=workspace
    )
    quality = quality or QualityWorkspaceService(
        db_path, diagnostics=diagnostics, repair=repair
    )
    security = security or SecurityWorkspaceService(db_path)
    dashboard = dashboard or DashboardService(
        db_path=db_path, diagnostics=diagnostics, security=security
    )
    return FirmwareAPIServer(
        (host, port), workspace, diagnostics, repair, quality, security, dashboard
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("PENROSE_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PENROSE_API_PORT", "8765")))
    parser.add_argument("--db-path", default=None, help="Optional SQLite database path")
    args = parser.parse_args(argv)

    # Phase 11 startup preflight: fail closed on blocking checks (for example a
    # read-only data directory) and surface actionable detail before binding.
    security = SecurityWorkspaceService(args.db_path)
    health = security.health()
    if health["status"] == "blocked":
        blocking = ", ".join(health.get("blocking_checks", [])) or "unknown"
        _log.error("startup preflight blocked by: %s", blocking)
        print(f"Startup preflight blocked by: {blocking}", file=sys.stderr)
        for check in health.get("checks", []):
            if check.get("status") == "fail":
                print(f"  {check['name']}: {check.get('detail', '')}", file=sys.stderr)
        print("Fix the checks above and restart the server.", file=sys.stderr)
        return 2
    for check in health.get("checks", []):
        if check.get("status") in {"warn", "info"}:
            _log.info("preflight %s: %s", check.get("name"), check.get("detail"))

    server = build_server(args.host, args.port, args.db_path, security=security)
    host, port = server.server_address[:2]
    _log.info("API listening on http://%s:%s", host, port)
    print(f"Penrose firmware API listening on http://{host}:{port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
