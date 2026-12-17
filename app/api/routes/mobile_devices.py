"""Find My Phone API routes."""

from app.api.errors import APIError


class MobileDeviceRoutes:
    @property
    def mobile_devices(self):
        return self.server.mobile_devices

    def _get_mobile_devices(self, path, query):
        if path == "/api/mobile-devices":
            identity = self._identity(query=query)
            return 200, self.mobile_devices.list_for_owner(identity)
        return None

    def _post_mobile_devices(self, path, body):
        if path == "/api/mobile-devices":
            identity = self._identity(body=body)
            return 201, self.mobile_devices.register(
                identity, device_name=body.get("device_name", "Android device")
            )
        if path == "/api/mobile-devices/pair":
            return 200, self.mobile_devices.pair(
                body.get("pairing_code"), manufacturer=body.get("manufacturer", ""),
                model=body.get("model", ""), android_version=body.get("android_version", ""),
            )
        if path == "/api/mobile-devices/location":
            return 201, self.mobile_devices.report(
                body.get("agent_token"), body.get("latitude"), body.get("longitude"),
                accuracy_m=body.get("accuracy_m"), recorded_at=body.get("recorded_at"),
            )
        if path.startswith("/api/mobile-devices/") and path.endswith("/revoke"):
            identity = self._identity(body=body)
            raw_id = path.split("/")[-2]
            try:
                device_id = int(raw_id)
            except ValueError as exc:
                raise APIError(400, "device id must be an integer") from exc
            return 200, self.mobile_devices.revoke(identity, device_id)
        return None
