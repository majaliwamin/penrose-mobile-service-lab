"""Find My Phone account and paired-agent API routes."""


class FindMyPhoneRoutes:
    """Authenticated account routes plus narrowly scoped paired-agent endpoints."""

    def _get_find_my_phone(self, path, query):
        if path == "/api/find-my-phone/devices":
            identity = self._identity(query=query)
            return 200, self.server.find_my_phone.list_devices(actor=identity["actor"])
        return None

    def _post_find_my_phone(self, path, body):
        service = self.server.find_my_phone
        if path == "/api/find-my-phone/devices":
            identity = self._identity(body=body)
            return 201, service.register_device(
                actor=identity["actor"],
                label=body.get("label"),
                manufacturer=body.get("manufacturer", ""),
                model=body.get("model", ""),
            )
        if path == "/api/find-my-phone/agent/pair":
            return 201, service.pair_agent(
                pairing_code=body.get("pairing_code"),
                agent_version=body.get("agent_version", ""),
                attempt_key=(self.headers.get("X-Penrose-Client-IP") or (self.client_address[0] if self.client_address else "unknown")),
            )
        if path == "/api/find-my-phone/agent/heartbeat":
            return 200, service.agent_heartbeat(
                agent_token=self._request_token(body),
                permission_granted=body.get("location_permission") is True,
            )
        if path == "/api/find-my-phone/agent/location":
            return 201, service.record_location(
                agent_token=self._request_token(body),
                latitude=body.get("latitude"),
                longitude=body.get("longitude"),
                accuracy=body.get("accuracy_metres"),
                recorded_at=body.get("recorded_at"),
                permission_granted=body.get("location_permission") is True,
            )
        if path.startswith("/api/find-my-phone/devices/") and path.endswith("/remove"):
            identity = self._identity(body=body)
            device_id = path[len("/api/find-my-phone/devices/"):-len("/remove")].strip("/")
            return 200, service.remove_device(actor=identity["actor"], device_id=device_id)
        return None
