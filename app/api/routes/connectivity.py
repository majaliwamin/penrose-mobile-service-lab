"""Device connectivity, wireless setup and mirror input routes."""

from app.api.errors import APIError
from app.services.connectivity.guided_diagnostics import build_verification_report


class ConnectivityRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_connectivity(self, path, query):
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

    def _post_mirror_input(self, path, body):
        if path in {"/api/mirror/input", "/api/mirror/control"}:
            identity = self._connectivity_identity(body=body, action="input")
            if path == "/api/mirror/control":
                return 200, self.mirror.control(identity, body)
            return 200, self.mirror.input(identity, body)
        return None

    def _post_connectivity(self, path, body):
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
        return None
