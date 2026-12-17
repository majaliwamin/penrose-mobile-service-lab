from types import SimpleNamespace

from app.api.routes.find_my_phone import FindMyPhoneRoutes
from app.api.routes.pages import STATIC_ASSETS
from app.services.find_my_phone import FindMyPhoneService


class RouteHarness(FindMyPhoneRoutes):
    def __init__(self, service):
        self.server = SimpleNamespace(find_my_phone=service)
        self.client_address = ("127.0.0.1", 12345)
        self.headers = {}
        self.agent_token = ""

    def _identity(self, *, body=None, query=None, permission=None):
        return {"actor": "owner-account", "role": "technician"}

    def _request_token(self, body=None, query=None):
        return self.agent_token


def test_find_my_phone_routes_register_pair_heartbeat_and_location(tmp_path):
    service = FindMyPhoneService(tmp_path / "find-phone.sqlite3")
    routes = RouteHarness(service)

    status, registered = routes._post_find_my_phone(
        "/api/find-my-phone/devices",
        {"label": "Galaxy M13", "manufacturer": "Samsung", "model": "Galaxy M13"},
    )
    assert status == 201
    assert registered["device"]["status"] == "pending_pairing"

    status, paired = routes._post_find_my_phone(
        "/api/find-my-phone/agent/pair",
        {"pairing_code": registered["pairing_code"], "agent_version": "test"},
    )
    assert status == 201 and paired["paired"] is True
    routes.agent_token = paired["agent_token"]

    status, heartbeat = routes._post_find_my_phone(
        "/api/find-my-phone/agent/heartbeat", {"location_permission": True}
    )
    assert status == 200 and heartbeat["accepted"] is True

    status, location = routes._post_find_my_phone(
        "/api/find-my-phone/agent/location",
        {
            "latitude": -15.7861,
            "longitude": 35.0058,
            "accuracy_metres": 12,
            "location_permission": True,
        },
    )
    assert status == 201 and location["accepted"] is True

    status, listed = routes._get_find_my_phone("/api/find-my-phone/devices", {})
    assert status == 200
    assert listed["devices"][0]["last_location"]["latitude"] == -15.7861


def test_find_my_phone_frontend_module_is_in_static_asset_allowlist():
    assert STATIC_ASSETS["find_my_phone.js"] == "text/javascript; charset=utf-8"
