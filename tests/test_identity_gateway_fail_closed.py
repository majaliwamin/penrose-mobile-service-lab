"""Fail-closed behaviour when the extracted identity process is unavailable."""

import threading

from app.api.application import build_server
from app.core.database import init_db
from app.identity_service.client import IdentityServiceClient

from test_identity_gateway_integration import SERVICE_TOKEN, _api_request


def test_gateway_fails_closed_when_identity_service_is_unavailable(tmp_path):
    db_path = tmp_path / "gateway-fail-closed.sqlite3"
    init_db(db_path)
    client = IdentityServiceClient(
        "http://127.0.0.1:1", SERVICE_TOKEN, timeout=0.2
    )
    api = build_server(
        "127.0.0.1", 0, db_path, identity_client=client
    )
    thread = threading.Thread(target=api.serve_forever, daemon=True)
    thread.start()
    host, port = api.server_address
    try:
        status, payload = _api_request(
            f"http://{host}:{port}", "/api/auth/status"
        )
        assert status == 503
        assert payload["error"] == "Identity Service is unavailable"
    finally:
        api.shutdown()
        api.server_close()
        thread.join(timeout=2)
