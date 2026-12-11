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
import base64
import hashlib
import json
import os
import struct
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from app import __version__
from app.core.audit import AuditService
from app.core.logging import get_logger
from app.models.firmware import SourceClassification
from app.services.connectivity.device_diagnostics import (
    AndroidDeviceDiagnostics,
    DeviceDiagnosticsError,
)
from app.services.connectivity.guided_diagnostics import build_verification_report
from app.services.connectivity.mirror import DeviceMirrorService, MirrorUnavailable
from app.services.connectivity.remote import RemoteAccessError, RemoteAccessService
from app.services.connectivity.service import (
    ConnectivityBlocked,
    ConnectivityWorkspaceService,
)
from app.services.connectivity.validation import ConnectivityValidationError
from app.services.connectivity.wireless import WirelessSetupService
from app.services.dashboard import DashboardService
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.hardware_catalogue import validate_hardware_catalogue
from app.services.diagnostics.physical_pcb_verification import (
    PCBVerificationError,
    PhysicalPCBVerificationService,
)
from app.services.firmware.schemas import DeviceContext
from app.services.firmware.workspace import FirmwareWorkspaceService
from app.services.intelligence import PenroseIntelligence
from app.services.maintenance import MaintenanceService
from app.services.pilot import (
    DeploymentPackageService,
    FeedbackIncorporationService,
    PilotValidationService,
    ReleaseReadinessService,
)
from app.services.pilot.common import (
    EVIDENCE_STATUSES,
    EXPORT_FORMATS,
    SIGNOFF_STATUSES,
)
from app.services.pilot.pilot_validation_service import (
    HARDWARE_CHECKLIST_INSTRUCTIONS,
    HARDWARE_REQUIRED_CASE_TYPES,
)
from app.services.quality import QualityWorkspaceService
from app.services.remote_workstation.config import (
    RemoteFeatureDisabled,
    RemoteWorkstationConfig,
)
from app.services.remote_workstation.session import (
    RemoteWorkstationService,
    SessionNotFound,
    SessionStateError,
)
from app.services.remote_workstation.stream import StreamError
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

    @property
    def connectivity(self):
        return self.server.connectivity

    @property
    def pilot(self):
        return self.server.pilot

    @property
    def mirror(self):
        return self.server.mirror

    @property
    def wireless(self):
        return self.server.wireless

    @property
    def remote_access(self):
        return self.server.remote_access

    @property
    def feedback(self):
        return self.server.feedback

    @property
    def release(self):
        return self.server.release

    @property
    def packages(self):
        return self.server.packages

    @property
    def maintenance(self):
        return self.server.maintenance

    @property
    def remote(self):
        return self.server.remote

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
            if method == "GET" and path == "/dead-phone":
                dead_phone_ui = Path(__file__).with_name("static") / "dead_phone.html"
                try:
                    html = dead_phone_ui.read_text(encoding="utf-8")
                except OSError as exc:
                    raise APIError(500, "dead-phone laboratory UI is unavailable") from exc
                self._send_html(html)
                return
            if method == "GET" and path == "/hardware":
                hardware_ui = Path(__file__).with_name("static") / "hardware.html"
                try:
                    html = hardware_ui.read_text(encoding="utf-8")
                except OSError as exc:
                    raise APIError(500, "hardware intelligence UI is unavailable") from exc
                self._send_html(html)
                return
            if method == "GET" and path == "/remote-workstation":
                remote_ui = Path(__file__).with_name("static") / "remote_workstation.html"
                try:
                    html = remote_ui.read_text(encoding="utf-8")
                except OSError as exc:
                    raise APIError(500, "remote workstation UI is unavailable") from exc
                self._send_html(html)
                return
            if (
                method == "GET"
                and path.startswith("/api/remote/sessions/")
                and path.endswith("/stream")
            ):
                self._remote_websocket(path, query)
                return
            if (
                method == "GET"
                and path.startswith("/api/remote/evidence/")
                and path.endswith("/file")
            ):
                self._remote_evidence_file(path, query)
            if method == "GET" and path == "/api/mirror/frame":
                identity = self._connectivity_identity(query=query, action="view")
                frame = self.mirror.frame(self._query_value(query, "serial"), identity)
                self._send_bytes(200, "image/png", frame)
                return
            if method == "GET":
                status, payload = self._get(path, query)
            else:
                status, payload = self._post(path, self._read_json())
        except APIError as exc:
            status, payload = exc.status, {"error": exc.message}
        except RemoteFeatureDisabled as exc:
            status, payload = 409, {"error": str(exc)}
        except SessionNotFound as exc:
            status, payload = 404, {"error": str(exc)}
        except SessionStateError as exc:
            status, payload = 409, {"error": str(exc)}
        except ConnectivityBlocked as exc:
            status, payload = 429, {"error": str(exc)}
        except MirrorUnavailable as exc:
            status, payload = 503, {"error": str(exc)}
        except RemoteAccessError as exc:
            status, payload = 400, {"error": str(exc)}
        except PermissionError as exc:
            status, payload = 403, {"error": str(exc)}
        except ConnectivityValidationError as exc:
            status, payload = 400, {"error": str(exc)}
        except DeviceDiagnosticsError as exc:
            status, payload = 400, {"error": str(exc)}
        except PCBVerificationError as exc:
            status, payload = 400, {"error": str(exc)}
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

    def _connectivity_identity(self, *, body=None, query=None, action="view"):
        """Resolve identity and append a blocked event if authentication fails."""
        try:
            return self._identity(body=body, query=query)
        except PermissionError:
            self.connectivity.audit_blocked(
                {}, action=action, reason="authentication_denied"
            )
            raise

    def _pilot_identity(self, *, body=None, query=None, path="", permission=None):
        """Resolve a Phase 14 caller and audit denied privileged actions."""
        try:
            return self._identity(
                body=body, query=query, permission=permission, legacy_enforce=True
            )
        except PermissionError:
            try:
                resolved = self.security.resolve(token=self._request_token(body, query))
                actor = resolved["actor"]
                role = resolved["role"]
            except Exception:  # noqa: BLE001 - fall back to safe request metadata
                actor = (body or {}).get("actor") or self._query_value(query or {}, "actor") or "local-user"
                role = (body or {}).get("role") or self._query_value(query or {}, "role") or "unknown"
            try:
                self.pilot.audit.record_lifecycle(
                    "release.blocked", actor=actor, role=role,
                    target_type="api", target_id=path, outcome="permission_denied",
                    permission=permission,
                )
            except Exception:  # noqa: BLE001 - deny must still return 403
                _log.debug("could not audit denied Phase 14 request")
            raise

    @staticmethod
    def _pilot_permission(path, method):
        """Map Phase 14 routes to existing Phase 11 permissions."""
        read = {
            "/api/pilot": "pilot.view",
            "/api/pilot/capabilities": "pilot.view",
            "/api/pilot/plans": "pilot.view",
            "/api/pilot/runs": "pilot.view",
            "/api/pilot/items": "pilot.view",
            "/api/pilot/feedback": "pilot.view",
            "/api/pilot/dispositions": "pilot.view",
            "/api/pilot/blockers": "pilot.view",
            "/api/pilot/limitations": "pilot.view",
            "/api/pilot/readiness": "release.view",
            "/api/pilot/manifests": "release.view",
            "/api/pilot/packages": "release.view",
            "/api/pilot/audit": "audit.view",
        }
        if method == "GET":
            if path in read:
                return read[path]
            if path.startswith(("/api/pilot/plans/", "/api/pilot/runs/")):
                return "pilot.view"
            if path.startswith("/api/pilot/manifests/"):
                return "release.view"
            return None
        write = {
            "/api/pilot/plans": "pilot.run",
            "/api/pilot/feedback": "pilot.run",
            "/api/pilot/blockers": "pilot.run",
            "/api/pilot/limitations": "pilot.run",
            "/api/pilot/readiness": "release.view",
            "/api/pilot/manifests": "release.prepare",
            "/api/pilot/packages": "release.prepare",
        }
        if path in write:
            return write[path]
        if path.endswith("/runs"):
            return "pilot.run"
        if path.endswith(("/result", "/evidence")):
            return "pilot.run"
        if path.endswith(("/signoff", "/link")):
            return "pilot.signoff"
        if path.endswith("/resolve"):
            return "pilot.run"
        if path.endswith(("/waive", "/verify")):
            return "release.prepare"
        return None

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
        if path.startswith("/api/remote"):
            return 200, self._remote_get(path, query)

        if path == "/api/intelligence/status":
            self._identity(query=query, permission="diagnostics.view")
            return 200, {
                "assistant": "Penrose Intelligence",
                "local_specialists": 4,
                "cloud_configured": self.server.intelligence.cloud.configured(),
                "mode": "hybrid",
                "execution": "analysis_only",
            }

        if path == "/api/hardware/verification/targets":
            identity = self._identity(query=query, permission="diagnostics.view")
            targets = []
            for device in self.connectivity.devices(identity, include_target=False):
                device_id = device.get("device_id")
                identification = device.get("identification")
                if not isinstance(device_id, str) or not isinstance(identification, dict):
                    continue
                if str(device.get("freshness", "")).casefold() != "fresh":
                    continue
                detected = {}
                for field in ("manufacturer", "model", "variant"):
                    item = identification.get(field)
                    if not isinstance(item, dict) or item.get("status") != "detected":
                        break
                    value = item.get("value")
                    if not isinstance(value, str) or not value.strip():
                        break
                    detected[field] = value.strip()
                if len(detected) != 3:
                    continue
                targets.append({
                    "device_ref": self.server.pcb_verification.device_reference(device_id),
                    **detected,
                    "freshness": "Fresh",
                    "transport": device.get("transport", "unknown"),
                })
            return 200, {"targets": targets, "policy": "fresh_connected_device_and_detected_model_variant_only"}
        if path == "/api/hardware/verification":
            self._identity(query=query, permission="diagnostics.view")
            status_filter = self._query_value(query, "status")
            limit = self._as_int(self._query_value(query, "limit") or "100", "limit")
            return 200, {"records": self.server.pcb_verification.list_records(
                status=status_filter, limit=limit
            )}
        if path.startswith("/api/hardware/verification/") and path.endswith("/image"):
            self._identity(query=query, permission="diagnostics.view")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.evidence_image(record_id)

        if path == "/api/hardware/catalogue":
            self._identity(query=query, permission="diagnostics.view")
            catalogue_path = Path(__file__).resolve().parents[1] / "resources" / "hardware_intelligence" / "catalogue.json"
            try:
                raw_catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
                catalogue = validate_hardware_catalogue(raw_catalogue)
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                _log.exception("hardware catalogue could not be loaded")
                raise APIError(503, "hardware reference catalogue is unavailable or invalid") from exc
            return 200, {
                "schema_version": 1,
                "boards": catalogue["boards"],
                "sources": catalogue["sources"],
                "components": catalogue["components"],
                "nets": catalogue["nets"],
                "test_points": catalogue["test_points"],
                "repair_cases": catalogue["repair_cases"],
                "measurements": catalogue["measurements"],
                "viewer_capabilities": {
                    "zoom": True, "pan": True, "layer_selection": True,
                    "component_search": True, "net_tracing": False,
                    "verified_board_image_available": False,
                },
                "safety": {
                    "exact_board_revision_required": True,
                    "unverified_images_hidden": True,
                    "generated_images": False,
                    "guessed_coordinates": False,
                },
            }
        if path == "/api/hardware/board-image":
            self._identity(query=query, permission="diagnostics.view")
            # Browser-selected catalogue entries are not proof of the connected phone.
            # Until server-side detection exposes an exact physical PCB revision,
            # never serve an image, even when a curated asset exists.
            raise APIError(
                409,
                "Visual localisation unavailable - exact physical board revision has not been verified by device detection.",
            )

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
                    "audited; Bluetooth is reported unsupported. No IMEI tracking or device "
                    "modification is implemented."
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

        if path == "/api/diagnostics/dead-phone-raw-usb-scan":
            identity = self._connectivity_identity(query=query, action="usb_diagnostics")
            from app.services.connectivity.raw_usb import scan_raw_usb
            result = scan_raw_usb()
            result.update({
                "assessment_type": "dead_phone_raw_usb_scan",
                "device_power_or_state_changed": False,
                "interpretation": (
                    "A supported USB boot or recovery interface was enumerated. This confirms only "
                    "the reported USB mode, not that the phone is otherwise healthy."
                    if result.get("devices") else
                    "No allowlisted raw USB mode was enumerated. This does not prove the phone or motherboard is dead."
                ),
                "limitations": [
                    "VID/PID matches identify a USB interface mode, not the exact phone model or PCB revision.",
                    "Some preloader interfaces are brief and may be missed by a one-time scan.",
                    "Unknown or vendor-specific IDs are intentionally not classified.",
                    "No USB interface is claimed and no control, bulk or firmware operation is performed.",
                ],
            })
            return 200, result

        if path == "/api/diagnostics/dead-phone-usb-scan":
            identity = self._connectivity_identity(query=query, action="usb_diagnostics")
            evidence = self.connectivity.usb_diagnostics(identity)
            return 200, {
                "assessment_type": "dead_phone_read_only_usb_scan",
                "scope": "host-side ADB and Fastboot enumeration only",
                "raw_usb_boot_modes_scanned": False,
                "device_power_or_state_changed": False,
                "interpretation": (
                    "No enumeration is not proof of a dead motherboard. "
                    "A damaged port, cable, driver, host permission, battery or device boot state may prevent detection."
                ),
                "evidence": evidence,
            }
        if path == "/api/mirror":
            identity = self._connectivity_identity(query=query, action="view")
            return 200, self.mirror.status(identity)

        connectivity = self.connectivity
        if path.startswith("/api/connectivity"):
            identity = self._connectivity_identity(query=query, action="view")
            if path == "/api/connectivity":
                return 200, connectivity.snapshot(identity, include_target=True)
            if path == "/api/connectivity/report":
                # Phase 13 exposes the Phase 12 consolidated report using only
                # evidence already held by the connectivity workspace. This
                # route deliberately does not trigger discovery or USB commands.
                return 200, connectivity.technician_report(identity)
            if path == "/api/connectivity/remote/progress":
                return 200, self.remote_access.progress(identity)
            if path == "/api/connectivity/remote":
                return 200, self.remote_access.status(identity)
            if path == "/api/connectivity/transports":
                connectivity.require_view(identity)
                return 200, {"transports": connectivity.assessments(identity)}
            if path == "/api/connectivity/devices":
                connectivity.require_view(identity)
                return 200, {
                    "devices": connectivity.devices(identity, include_target=True),
                    "errors": connectivity.errors,
                }
            if path == "/api/connectivity/settings":
                connectivity.require_view(identity)
                return 200, connectivity.config.to_dict()
            if path == "/api/connectivity/usb":
                return 200, connectivity.usb_diagnostics(identity)
            if path == "/api/connectivity/toolchain":
                return 200, {"tools": connectivity.toolchain(identity)}
            if path == "/api/connectivity/apple":
                return 200, connectivity.apple_diagnostics(identity)
            if path == "/api/connectivity/audit":
                limit = self._query_value(query, "limit")
                return 200, {
                    "events": connectivity.audit_events(
                        identity, limit=self._as_int(limit, "limit") if limit else 200
                    )
                }
            raise APIError(404, f"unknown connectivity endpoint: {path}")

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

        if path.startswith("/api/maintenance"):
            if path == "/api/maintenance":
                identity = self._identity(
                    query=query, permission="maintenance.view", legacy_enforce=True
                )
                return 200, {
                    "capabilities": self.maintenance.capabilities(),
                    "jobs": self.maintenance.list_jobs(identity),
                    "history": self.maintenance.list_history(limit=100, identity=identity),
                }
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/history"):
                identity = self._identity(
                    query=query, permission="maintenance.view", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, {"history": self.maintenance.list_history(job_id=job_id, identity=identity)}
            raise APIError(404, f"unknown maintenance endpoint: {path}")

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
        if path == "/api/diagnostics/instrument-capabilities":
            return 200, {
                "adapters": diagnostics.instrument_capabilities(),
                "physical_validation": "not_run",
                "note": "Driver availability is detected; no reading is simulated.",
            }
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
        if path.startswith("/api/remote"):
            status, payload = self._remote_post(path, body)
            return status, payload
        if path == "/api/hardware/verification":
            identity = self._identity(body=body, permission="diagnostics.view")
            targets = []
            for device in self.connectivity.devices(identity, include_target=False):
                device_id = device.get("device_id")
                identification = device.get("identification")
                if not isinstance(device_id, str) or not isinstance(identification, dict):
                    continue
                if str(device.get("freshness", "")).casefold() != "fresh":
                    continue
                detected = {}
                for field in ("manufacturer", "model", "variant"):
                    item = identification.get(field)
                    if not isinstance(item, dict) or item.get("status") != "detected":
                        break
                    value = item.get("value")
                    if not isinstance(value, str) or not value.strip():
                        break
                    detected[field] = value.strip()
                if len(detected) == 3:
                    targets.append((
                        self.server.pcb_verification.device_reference(device_id),
                        detected,
                    ))
            device_ref = body.get("device_ref")
            match = next((item for item in targets if item[0] == device_ref), None)
            if match is None:
                raise APIError(409, "The selected device is no longer freshly connected with independently detected model, manufacturer and variant.")
            return 201, self.server.pcb_verification.submit(
                body, actor=identity.get("actor", "local-user"),
                detected_identity=match[1],
            )
        if path.startswith("/api/hardware/verification/") and path.endswith("/approve"):
            identity = self._identity(body=body, permission="diagnostics.view")
            if identity.get("role") != "administrator":
                raise PermissionError("administrator role is required for independent PCB evidence approval.")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.approve(
                record_id, verifier=identity.get("actor", "administrator"),
                confirm=body.get("confirm") is True,
                verification_reference=body.get("verification_reference"),
                verification_notes=body.get("verification_notes"),
            )
        if path.startswith("/api/hardware/verification/") and path.endswith("/reject"):
            identity = self._identity(body=body, permission="diagnostics.view")
            if identity.get("role") != "administrator":
                raise PermissionError("administrator role is required for independent PCB evidence review.")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.reject(
                record_id, verifier=identity.get("actor", "administrator"),
                reason=body.get("reason"),
            )
        if path == "/api/intelligence/chat":
            identity = self._identity(body=body, permission="diagnostics.view")
            return 200, self.server.intelligence.chat(
                message=body.get("message"), history=body.get("history"),
                context=body.get("context"), actor=identity.get("actor", "local-user"),
            )
        workspace = self.workspace
        if path == "/api/mirror/input":
            identity = self._connectivity_identity(body=body, action="input")
            return 200, self.mirror.input(identity, body)

        permission = self._permission_for_post(path)
        if permission:
            self._identity(body=body, permission=permission)

        if path == "/api/diagnostics/dead-phone-detection":
            identity = self._connectivity_identity(body=body, action="discovery")
            snapshot = self.connectivity.refresh(identity)
            adb_fastboot_devices = [
                device for device in snapshot.get("devices", [])
                if device.get("transport") in {"usb_adb", "usb_fastboot"}
            ]
            self._connectivity_identity(body=body, action="usb_diagnostics")
            from app.services.connectivity.raw_usb import scan_raw_usb
            raw_usb = scan_raw_usb()
            detected = adb_fastboot_devices + raw_usb.get("devices", [])
            return 200, {
                "assessment_type": "dead_phone_usb_discovery",
                "generated_at": snapshot.get("generated_at"),
                "scan_status": (
                    "completed_with_errors"
                    if snapshot.get("errors") or raw_usb.get("status") != "completed"
                    else "completed"
                ),
                "detected_devices": detected,
                "detected_device_count": len(detected),
                "adb_fastboot_count": len(adb_fastboot_devices),
                "raw_usb": raw_usb,
                "transport_capabilities": snapshot.get("transports", []),
                "errors": snapshot.get("errors", []) + raw_usb.get("errors", []),
                "interpretation": (
                    "One or more USB communication or boot-mode interfaces were detected. "
                    "This confirms only the observed interface state, not overall device health."
                    if detected else
                    "No supported ADB, Fastboot or allowlisted raw USB interface was detected. "
                    "This does not prove that the phone or motherboard is electrically dead."
                ),
                "limitations": [
                    "Raw USB identity is VID/PID mode-only and does not establish exact phone model or PCB revision.",
                    "Some preloader interfaces are brief and may be missed by a one-time scan.",
                    "Unknown vendor/product IDs are intentionally not classified.",
                    "No power is applied, no USB interface is claimed and no device state is changed.",
                    "A phone with a damaged or disconnected USB port must proceed to qualified model-specific board-side assessment.",
                ],
            }

        if path == "/api/diagnostics/dead-phone-assessment":
            self._identity(body=body, permission="diagnostics.view")
            from app.services.diagnostics.dead_phone_assessment import assess_dead_phone
            try:
                payload = body.get("assessment", body)
                return 200, assess_dead_phone(payload)
            except (TypeError, ValueError) as exc:
                raise APIError(400, str(exc)) from exc

        connectivity = self.connectivity
        connectivity_actions = {
            "/api/connectivity/refresh": "discovery",
            "/api/connectivity/verification": "discovery",
            "/api/connectivity/device-diagnostics": "discovery",
            "/api/connectivity/mdns": "mdns",
            "/api/connectivity/connect": "connect",
            "/api/connectivity/disconnect": "disconnect",
            "/api/connectivity/tcpip": "tcpip",
            "/api/connectivity/pair": "pair",
            "/api/connectivity/wireless/discover": "discovery",
            "/api/connectivity/wireless/pair": "pair",
            "/api/connectivity/wireless/connect": "connect",
            "/api/connectivity/wireless/handover": "tcpip",
            "/api/connectivity/remote/connect": "connect",
            "/api/connectivity/remote/pair": "pair",
            "/api/connectivity/settings": "settings",
        }
        if path.startswith("/api/connectivity/"):
            action = connectivity_actions.get(path)
            if not action:
                raise APIError(404, f"unknown connectivity endpoint: {path}")
            identity = self._connectivity_identity(body=body, action=action)
            if path == "/api/connectivity/wireless/discover":
                return 200, self.wireless.discover(identity)
            if path == "/api/connectivity/wireless/pair":
                return 200, self.wireless.pair(
                    identity,
                    pairing_code=body.get("pairing_code"),
                    endpoint=body.get("endpoint") or None,
                )
            if path == "/api/connectivity/wireless/connect":
                return 200, self.wireless.connect(identity)
            if path == "/api/connectivity/wireless/handover":
                return 200, self.wireless.handover(
                    identity,
                    serial=body.get("serial") or None,
                    port=body.get("port") or None,
                )
            if path == "/api/connectivity/remote/connect":
                return 200, self.remote_access.connect(
                    identity,
                    peer=body.get("peer") or None,
                    endpoint=body.get("endpoint") or None,
                    port=body.get("port") or None,
                    budget_seconds=body.get("budget_seconds"),
                )
            if path == "/api/connectivity/remote/pair":
                return 200, self.remote_access.pair(
                    identity,
                    peer=body.get("peer") or None,
                    endpoint=body.get("endpoint") or None,
                    pairing_code=body.get("pairing_code"),
                    port=body.get("port") or None,
                    budget_seconds=body.get("budget_seconds"),
                )
            if path == "/api/connectivity/refresh":
                return 200, connectivity.refresh(identity)
            if path == "/api/connectivity/verification":
                usb = connectivity.usb_diagnostics(identity)
                mdns = connectivity.mdns(identity)
                snapshot = connectivity.snapshot(identity)
                return 200, build_verification_report(usb, mdns, snapshot)
            if path == "/api/connectivity/device-diagnostics":
                serial = body.get("serial")
                sections = body.get("sections")
                return 200, self.server.device_diagnostics.collect(
                    serial, sections=sections, identity=identity
                )
            if path == "/api/connectivity/mdns":
                return 200, connectivity.mdns(identity)
            if path == "/api/connectivity/connect":
                return 200, connectivity.connect(identity, endpoint=body.get("endpoint"))
            if path == "/api/connectivity/disconnect":
                return 200, connectivity.disconnect(identity, endpoint=body.get("endpoint"))
            if path == "/api/connectivity/tcpip":
                return 200, connectivity.tcpip(
                    identity, port=body.get("port"), serial=body.get("serial")
                )
            if path == "/api/connectivity/pair":
                return 200, connectivity.pair(
                    identity, endpoint=body.get("endpoint"),
                    pairing_code=body.get("pairing_code"),
                )
            values = body.get("values")
            if not isinstance(values, dict):
                values = {
                    key: value for key, value in body.items()
                    if key in connectivity.config.to_dict()
                }
            return 200, connectivity.settings(identity, values=values)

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

        if path.startswith("/api/maintenance"):
            if path == "/api/maintenance/jobs":
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                return 201, self.maintenance.create_job(
                    name=body.get("name"), scope=body.get("scope"),
                    retention_days=body.get("retention_days", 30),
                    interval_hours=body.get("interval_hours", 24),
                    enabled=body.get("enabled", False),
                    dry_run_default=body.get("dry_run_default", True),
                    identity=identity,
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/enable"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.set_enabled(
                    job_id, enabled=True, identity=identity
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/disable"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.set_enabled(
                    job_id, enabled=False, identity=identity
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/preview"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.preview(job_id, identity=identity)
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/run"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                dry_run = body.get("dry_run")
                return 200, self.maintenance.run_now(
                    job_id, dry_run=dry_run, identity=identity
                )
            raise APIError(404, f"unknown maintenance endpoint: {path}")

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

    # ------------------------------------------------------- remote workstation
    @staticmethod
    def _remote_part(path, index):
        parts = path.strip("/").split("/")
        return parts[index] if len(parts) > index else ""

    def _remote_get(self, path, query):
        service = self.remote
        if path == "/api/remote/status":
            return service.status(self._identity(query=query))
        if path == "/api/remote/devices":
            return service.devices(self._identity(query=query))
        if path == "/api/remote/evidence":
            identity = self._identity(query=query, permission="diagnostics.view")
            limit = self._as_int(
                self._query_value(query, "limit") or "50", "limit"
            )
            return service.evidence(
                identity,
                session_id=self._query_value(query, "session_id"),
                limit=limit,
            )
        if path.startswith("/api/remote/evidence/"):
            identity = self._identity(query=query, permission="diagnostics.view")
            evidence_id = self._remote_part(path, 3)
            return self._remote_evidence_record(identity, evidence_id)
        if path.startswith("/api/remote/sessions/"):
            identity = self._identity(query=query, permission="diagnostics.view")
            session_id = self._remote_part(path, 3)
            action = self._remote_part(path, 4)
            if action == "snapshot":
                return service.live_snapshot(
                    identity,
                    session_id,
                    session_token=self._query_value(query, "session_token") or "",
                )
            return service.refresh(identity, session_id)
        raise APIError(404, f"unknown remote workstation endpoint: {path}")

    def _remote_evidence_record(self, identity, evidence_id):
        path, record = self.remote.evidence_file(identity, evidence_id)
        public = dict(record)
        public["url"] = f"/api/remote/evidence/{evidence_id}/file"
        public["exists"] = path.is_file()
        return public

    def _remote_post(self, path, body):
        service = self.remote
        if path == "/api/remote/sessions":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 201, service.connect(
                identity,
                body.get("device_ref"),
                consent=body.get("consent") is True,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if not path.startswith("/api/remote/sessions/"):
            raise APIError(404, f"unknown remote workstation endpoint: {path}")
        session_id = self._remote_part(path, 3)
        action = self._remote_part(path, 4)
        if action == "start":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.start(identity, session_id)
        if action in {"stop", "abort"}:
            identity = self._identity(body=body, permission="diagnostics.run")
            reason = str(body.get("reason") or "").strip()[:120]
            if action == "abort":
                return 200, service.abort(identity, session_id, reason)
            return 200, service.stop(
                identity, session_id,
                reason=reason if reason in {
                    "technician_stopped", "technician_disconnect",
                    "power_button", "user_request",
                } else "technician_stopped",
            )
        if action == "input":
            identity = self._identity(body=body, permission="diagnostics.run")
            command = body.get("command")
            if not isinstance(command, dict):
                command = body
            return 200, service.input(identity, session_id, command)
        if action == "stream-ticket":
            identity = self._identity(body=body, permission="diagnostics.view")
            return 200, service.issue_stream_ticket(identity, session_id)
        if action == "screenshot":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.screenshot(
                identity, session_id,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if action == "record" and self._remote_part(path, 5) == "start":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.record_start(identity, session_id)
        if action == "record" and self._remote_part(path, 5) == "stop":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.record_stop(identity, session_id)
        raise APIError(404, f"unknown remote workstation endpoint: {path}")

    def _remote_websocket(self, path, query):
        ticket = self._query_value(query, "ticket") or ""
        _session, stream = self.remote.redeem_stream_ticket(ticket)
        key = self.headers.get("Sec-WebSocket-Key", "").strip()
        if (
            not key
            or self.headers.get("Upgrade", "").lower() != "websocket"
            or self.headers.get("Sec-WebSocket-Version", "").strip() != "13"
        ):
            raise APIError(400, "a WebSocket upgrade request is required")
        accept = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
        ).digest()).decode("ascii")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        self.connection.settimeout(15)
        awaiting_keyframe = True
        try:
            stream.request_keyframe()
        except StreamError:
            pass
        try:
            while True:
                frame = stream.get(timeout=1.0)
                if frame is None:
                    if not stream.health().get("connected"):
                        break
                    continue
                kind = frame[4] if len(frame) > 5 else 0
                flags = frame[5] if len(frame) > 5 else 0
                if kind == 3:
                    if awaiting_keyframe and not (flags & 1):
                        continue
                    awaiting_keyframe = False
                elif kind not in {2, 5}:
                    continue
                self._ws_binary(frame)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.connection.close()
            except OSError:
                pass

    def _ws_binary(self, payload):
        length = len(payload)
        header = bytearray([0x82])
        if length < 126:
            header.append(length)
        elif length < 65536:
            header.append(126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", length))
        self.wfile.write(bytes(header))
        self.wfile.write(payload)
        self.wfile.flush()

    def _remote_evidence_file(self, path, query):
        evidence_id = self._remote_part(path, 3)
        identity = self._identity(query=query, permission="diagnostics.view")
        file_path, record = self.remote.evidence_file(identity, evidence_id)
        try:
            data = file_path.read_bytes()
        except OSError as exc:
            raise APIError(404, "evidence file is missing") from exc
        self.send_response(200)
        self.send_header(
            "Content-Type", str(record.get("media_type") or "application/octet-stream")
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Disposition",
            f'inline; filename="{record.get("file") or "evidence"}"',
        )
        self.end_headers()
        self.wfile.write(data)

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

    def _send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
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
                 dashboard=None, connectivity=None, pilot=None, feedback=None,
                 release=None, packages=None, maintenance=None, remote=None):
        self.workspace = workspace
        self.diagnostics = diagnostics
        self.repair = repair
        self.quality = quality
        self.security = security
        self.connectivity = connectivity or ConnectivityWorkspaceService(
            getattr(workspace, "db_path", None),
            audit=security.audit,
            rbac=security.rbac,
        )
        self.device_diagnostics = AndroidDeviceDiagnostics(self.connectivity)
        self.pcb_verification = PhysicalPCBVerificationService(getattr(workspace, "db_path", None))
        self.intelligence = PenroseIntelligence()
        self.mirror = DeviceMirrorService(self.connectivity)
        self.wireless = WirelessSetupService(self.connectivity)
        self.remote_access = RemoteAccessService(self.connectivity)
        gateway = getattr(self.diagnostics, "gateway", None)
        register_paths = getattr(self.connectivity, "register_tool_path_target", None)
        if gateway is not None and callable(register_paths):
            register_paths(gateway)
        self.dashboard = dashboard or DashboardService(
            db_path=getattr(workspace, "db_path", None),
            diagnostics=diagnostics,
            security=security,
            connectivity=self.connectivity,
        )
        db_path = getattr(workspace, "db_path", None)
        self.pilot = pilot or PilotValidationService(
            db_path, audit=security.audit, rbac=security.rbac
        )
        self.feedback = feedback or FeedbackIncorporationService(
            db_path, audit=security.audit, rbac=security.rbac, validation=self.pilot
        )
        self.release = release or ReleaseReadinessService(
            db_path, security=security, validation=self.pilot, feedback=self.feedback,
            audit=security.audit, rbac=security.rbac,
        )
        self.packages = packages or DeploymentPackageService(
            db_path, readiness=self.release, validation=self.pilot, feedback=self.feedback,
            audit=security.audit, rbac=security.rbac,
        )
        self.maintenance = maintenance or MaintenanceService(
            db_path, audit=security.audit, rbac=security.rbac
        )
        self.remote = remote or RemoteWorkstationService(
            db_path,
            config=RemoteWorkstationConfig.load(
                root=Path(__file__).resolve().parents[2]
            ),
            audit=security.audit,
            rbac=security.rbac,
            diagnostics=self.diagnostics,
        )
        super().__init__(address, FirmwareAPIHandler)

    def close(self):
        """Stop the in-process scheduler before releasing the listener."""
        try:
            self.remote.close_all()
        finally:
            try:
                self.maintenance.stop_scheduler()
            finally:
                super().server_close()


def build_server(host="127.0.0.1", port=8765, db_path=None, diagnostics=None,
                 repair=None, quality=None, security=None, dashboard=None,
                 connectivity=None, pilot=None, feedback=None, release=None,
                 packages=None, maintenance=None, remote=None):
    workspace = FirmwareWorkspaceService(db_path)
    diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
    repair = repair or RepairWorkspaceService(
        db_path, diagnostics=diagnostics, firmware=workspace
    )
    quality = quality or QualityWorkspaceService(
        db_path, diagnostics=diagnostics, repair=repair
    )
    security = security or SecurityWorkspaceService(db_path)
    connectivity = connectivity or ConnectivityWorkspaceService(
        db_path, audit=security.audit, rbac=security.rbac
    )
    dashboard = dashboard or DashboardService(
        db_path=db_path, diagnostics=diagnostics, security=security,
        connectivity=connectivity,
    )
    return FirmwareAPIServer(
        (host, port), workspace, diagnostics, repair, quality, security, dashboard,
        connectivity, pilot, feedback, release, packages, maintenance, remote,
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
    started = server.maintenance.start_scheduler()
    host, port = server.server_address[:2]
    _log.info("API listening on http://%s:%s", host, port)
    print(f"Penrose firmware API listening on http://{host}:{port}")
    print(
        "Maintenance scheduler: "
        + ("in-process and active while this API process runs" if started
           else "already active in this process")
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
