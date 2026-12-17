"""HTTP request handler composed from the bounded API route mixins."""

import json
import uuid
from http.server import BaseHTTPRequestHandler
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
from app.core.config import qr_dev_access_enabled
from app.core.logging import get_logger
from app.services.connectivity.device_diagnostics import DeviceDiagnosticsError
from app.services.connectivity.mirror import MirrorUnavailable
from app.services.connectivity.remote import RemoteAccessError
from app.services.connectivity.service import ConnectivityBlocked
from app.services.connectivity.validation import ConnectivityValidationError
from app.services.diagnostics.physical_pcb_verification import PCBVerificationError
from app.services.remote_workstation.config import RemoteFeatureDisabled
from app.services.remote_workstation.qr import QRAttemptError, QRAttemptNotFound, QRAttemptRejected
from app.services.remote_workstation.session import SessionNotFound, SessionStateError
from app.services.security.email_accounts import EmailDeliveryError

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
    def identity_client(self):
        return getattr(self.server, "identity_client", None)

    @property
    def qr_dev_access(self):
        """Development-only QR workflow fallback; never with an identity service."""
        return qr_dev_access_enabled() and self.identity_client is None

    def _qr_dev_path_allowed(self):
        """Limit the development identity to the QR/device workflow surface.

        Only the remote-workstation/QR routes and the hardware-intelligence
        routes (plus the read-only connectivity device evidence they require)
        are reachable through the development fallback. Administrative,
        diagnostics, dashboard, pilot, repair, quality and maintenance APIs
        stay on the normal authentication path.
        """
        path = urlparse(getattr(self, "path", "") or "").path.rstrip("/") or "/"
        if path in {"/api/remote", "/api/hardware", "/api/connectivity/devices"}:
            return True
        return path.startswith(("/api/remote/", "/api/hardware/"))

    def _dev_qr_identity(self):
        role = "technician"
        return {
            "session_id": None,
            "user_id": None,
            "username": "dev-qr-technician",
            "role": role,
            "actor": "dev-qr-technician",
            "auth_mode": "dev_qr_access",
            "token": None,
            "permissions": self.security.rbac.permissions_for(role),
        }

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
    def remote_qr(self):
        return self.server.remote_qr

    @property
    def registration(self):
        return self.server.registration

    def log_message(self, fmt, *args):
        message = fmt % args
        # Redact one-time QR/connect tokens from request logs.
        if "t=" in message:
            import re as _re
            message = _re.sub(r"([?&]t=)[^&\s]+", r"\1[redacted]", message)
        _log.info("http %s - %s", self.address_string(), message)

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_HEAD(self):
        # Serve the same status and headers as GET, but no body.
        self._head_only = True
        self._handle("GET")

    def do_OPTIONS(self):
        self.send_response(204)
        self.send_header("Allow", "GET, HEAD, POST, OPTIONS")
        self.send_header("Content-Length", "0")
        self.end_headers()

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
        except QRAttemptNotFound as exc:
            status, payload = 404, {"error": str(exc)}
        except QRAttemptRejected as exc:
            status, payload = 409, {"error": str(exc)}
        except QRAttemptError as exc:
            status, payload = 400, {"error": str(exc)}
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
        except EmailDeliveryError as exc:
            status, payload = 503, {"error": str(exc)}
        except ValueError as exc:
            status, payload = 400, {"error": str(exc)}
        except Exception:  # noqa: BLE001 - API clients must always receive JSON
            request_id = uuid.uuid4().hex[:12]
            _log.exception("unhandled API failure (request_id=%s)", request_id)
            status, payload = 500, {
                "error": "internal server error",
                "request_id": request_id,
            }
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
        token = self._request_token(body, query)
        requested_role = ((body or {}).get("role") or self._query_value(query or {}, "role"))
        requested_actor = ((body or {}).get("actor") or self._query_value(query or {}, "actor"))
        resolver = self.identity_client or self.security
        identity = None
        if self.qr_dev_access and self._qr_dev_path_allowed():
            if token:
                try:
                    identity = resolver.resolve(
                        token=token,
                        role=requested_role,
                        actor=requested_actor,
                        allow_legacy=self.identity_client is None,
                    )
                except PermissionError:
                    # Stale browser tokens must not block the development QR workflow.
                    identity = None
            if identity is None:
                identity = self._dev_qr_identity()
        else:
            identity = resolver.resolve(
                token=token,
                role=requested_role,
                actor=requested_actor,
                allow_legacy=self.identity_client is None,
            )
        if identity.get("auth_mode") == "legacy_local":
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

    def _write_body(self, body):
        # HEAD must advertise the same Content-Length as GET but send no body.
        if getattr(self, "_head_only", False):
            return
        self.wfile.write(body)

    def _send_json(self, status, payload):
        body = json.dumps(payload, ensure_ascii=False, default=str).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(body)

    def _send_bytes(self, status, content_type, body):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(body)

    def _wants_html(self):
        return "text/html" in self.headers.get("Accept", "").lower()

    def _send_html(self, html):
        body = html.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self._write_body(body)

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


