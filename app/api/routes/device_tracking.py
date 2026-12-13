"""Authenticated owner-only IMEI registry and carrier request routes."""
from app.api.errors import APIError
from app.services.device_tracking import DeviceTrackingError


class DeviceTrackingRoutes:
    def _get_device_tracking(self, path, query):
        if path == "/api/tracking/carriers":
            self._identity(query=query)
            return 200, {"carriers": [
                {
                    "id": "airtel_malawi", "name": "Airtel Malawi",
                    "status": "operator_authorization_required",
                    "live_location_available": False,
                    "integration_note": "No Malawi-specific subscriber-location API contract has been confirmed for Penrose.",
                    "developer_portal": "https://developers.airtel.africa/",
                },
                {
                    "id": "tnm", "name": "TNM",
                    "status": "operator_authorization_required",
                    "live_location_available": False,
                    "integration_note": "A subscriber-location API and partner access agreement have not been supplied to Penrose.",
                    "developer_contact": "developers@tnm.co.mw",
                },
            ]}
        if path not in {"/api/tracking/devices", "/api/tracking/carrier-requests"}:
            return None
        identity = self._identity(query=query)
        user_id = identity.get("user_id")
        try:
            if path == "/api/tracking/devices":
                return 200, {"devices": self.device_tracking.list_devices(user_id=user_id)}
            return 200, {"requests": self.device_tracking.list_carrier_requests(user_id=user_id)}
        except DeviceTrackingError as exc:
            raise APIError(403 if "authenticated" in str(exc) or "verify an email" in str(exc) else 400, str(exc)) from exc

    def _post_device_tracking(self, path, body):
        if not path.startswith("/api/tracking/"):
            return None
        if not isinstance(body, dict):
            raise APIError(400, "a JSON object is required")
        identity = self._identity(body=body)
        user_id = identity.get("user_id")
        try:
            if path == "/api/tracking/devices":
                return 201, {"device": self.device_tracking.register(
                    user_id=user_id, imei=body.get("imei"), sim_slot=body.get("sim_slot", 1),
                    manufacturer=body.get("manufacturer", ""), model=body.get("model", ""),
                    carrier=body.get("carrier", "unknown"),
                )}
            if path.startswith("/api/tracking/devices/") and path.endswith("/status"):
                device_id = int(path.strip("/").split("/")[3])
                return 200, {"device": self.device_tracking.set_status(
                    user_id=user_id, device_id=device_id, status=body.get("status"),
                )}
            if path == "/api/tracking/carrier-requests":
                return 201, {"request": self.device_tracking.prepare_carrier_request(
                    user_id=user_id, device_id=body.get("device_id"),
                    reason=body.get("reason", "lost_device"),
                )}

            if path.startswith("/api/tracking/carrier-requests/") and path.endswith("/operator-update"):
                identity = self._identity(body=body, permission="user.manage", legacy_enforce=True)
                request_id = int(path.strip("/").split("/")[3])
                return 200, {"request": self.device_tracking.update_carrier_request(
                    request_id=request_id, status=body.get("status"),
                    operator_reference=body.get("operator_reference", ""),
                    response_summary=body.get("response_summary", ""),
                ), "updated_by": identity.get("actor") or identity.get("username")}
        except (DeviceTrackingError, ValueError) as exc:
            raise APIError(403 if "verify an email" in str(exc) or "authenticated" in str(exc) else 400, str(exc)) from exc
        raise APIError(404, f"unknown device tracking endpoint: {path}")
