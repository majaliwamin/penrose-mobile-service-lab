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
from app.api.errors import APIError
from app.api.routes import (
    AdminRoutes,
    ConnectivityRoutes,
    CoreRoutes,
    DiagnosticsRoutes,
    HardwareRoutes,
    IntelligenceRoutes,
    MaintenanceRoutes,
    PageRoutes,
    PilotRoutes,
    QualityRoutes,
    RegistrationRoutes,
    RemoteWorkstationRoutes,
    RepairRoutes,
)
from app.core.logging import get_logger
from app.services.connectivity.device_diagnostics import (
    AndroidDeviceDiagnostics,
    DeviceDiagnosticsError,
)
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
from app.services.diagnostics.physical_pcb_verification import (
    PCBVerificationError,
    PhysicalPCBVerificationService,
)
from app.services.firmware.workspace import FirmwareWorkspaceService
from app.services.intelligence import PenroseIntelligence
from app.services.maintenance import MaintenanceService
from app.services.pilot import (
    DeploymentPackageService,
    FeedbackIncorporationService,
    PilotValidationService,
    ReleaseReadinessService,
)
from app.services.quality import QualityWorkspaceService
from app.services.registration import RegistrationService
from app.services.remote_workstation.config import (
    RemoteFeatureDisabled,
    RemoteWorkstationConfig,
)
from app.services.remote_workstation.session import (
    RemoteWorkstationService,
    SessionNotFound,
    SessionStateError,
)
from app.services.repair import RepairWorkspaceService
from app.services.security import SecurityWorkspaceService

MAX_BODY_BYTES = 1024 * 1024
_log = get_logger("api")


class FirmwareAPIHandler(
    PageRoutes,
    RegistrationRoutes,
    RemoteWorkstationRoutes,
    HardwareRoutes,
    IntelligenceRoutes,
    CoreRoutes,
    AdminRoutes,
    DiagnosticsRoutes,
    ConnectivityRoutes,
    PilotRoutes,
    MaintenanceRoutes,
    RepairRoutes,
    QualityRoutes,
    BaseHTTPRequestHandler,
):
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

    @property
    def registration(self):
        return self.server.registration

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
            if method == "GET" and path.startswith("/static/"):
                self._serve_static_asset(path)
                return
            if self._serve_page(method, path):
                return
            if self._serve_remote_stream(method, path, query):
                return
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
        for route in (
            self._get_registrations,
            self._get_remote,
            self._get_intelligence,
            self._get_hardware,
            self._get_core,
            self._get_admin,
            self._get_diagnostics,
            self._get_connectivity,
            self._get_pilot,
            self._get_maintenance,
            self._get_repair,
            self._get_quality,
        ):
            result = route(path, query)
            if result is not None:
                return result
        raise APIError(404, f"unknown endpoint: {path}")

    def _post(self, path, body):
        if path == "/api/registrations" or path.startswith("/api/registrations/"):
            return self._post_registrations(path, body)
        if path.startswith("/api/remote"):
            return self._remote_post(path, body)
        if path.startswith("/api/hardware"):
            return self._post_hardware(path, body)
        if path == "/api/intelligence/chat":
            return self._post_intelligence(path, body)
        if path == "/api/mirror/input":
            return self._post_mirror_input(path, body)

        permission = self._permission_for_post(path)
        if permission:
            self._identity(body=body, permission=permission)

        for route in (
            self._post_dead_phone,
            self._post_diagnostics,
            self._post_connectivity,
            self._post_pilot,
            self._post_maintenance,
            self._post_admin,
            self._post_import,
            self._post_repair,
            self._post_quality,
        ):
            result = route(path, body)
            if result is not None:
                return result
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
                 release=None, packages=None, maintenance=None, remote=None,
                 registration=None):
        self.workspace = workspace
        self.diagnostics = diagnostics
        self.repair = repair
        self.quality = quality
        self.security = security
        self.registration = registration or RegistrationService(
            getattr(workspace, "db_path", None), audit=security.audit
        )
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
                 packages=None, maintenance=None, remote=None, registration=None):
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
        registration,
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
