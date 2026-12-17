from types import SimpleNamespace

import pytest

from app.services.connectivity.mirror import DeviceMirrorService


class FakeRBAC:
    def require(self, _role, permission):
        assert permission in {"diagnostics.view", "diagnostics.run"}


class FakeConnectivity:
    def __init__(self):
        self.rbac = FakeRBAC()
        self.events = []

    def _identity(self, identity=None):
        return {
            "actor": (identity or {}).get("actor", "technician-1"),
            "role": (identity or {}).get("role", "technician"),
        }

    def _record(self, action, identity, outcome, **details):
        self.events.append((action, outcome, details))


def test_mirror_input_requires_explicit_server_side_control_grant():
    connectivity = FakeConnectivity()
    service = DeviceMirrorService(connectivity)
    identity = {"actor": "technician-1", "role": "technician"}
    service._run = lambda *_args, **_kwargs: SimpleNamespace(returncode=0, stderr="")

    with pytest.raises(PermissionError, match="explicitly enabled"):
        service.input(identity, {"serial": "M13-USB", "action": "key", "key": "home"})

    enabled = service.control(
        identity,
        {"serial": "M13-USB", "enabled": True, "consent": True},
    )
    assert enabled["control_enabled"] is True
    result = service.input(
        identity, {"serial": "M13-USB", "action": "key", "key": "home"}
    )
    assert result["status"] == "ok"

    disabled = service.control(identity, {"serial": "M13-USB", "enabled": False})
    assert disabled["control_enabled"] is False
    with pytest.raises(PermissionError, match="explicitly enabled"):
        service.input(identity, {"serial": "M13-USB", "action": "key", "key": "home"})


def test_mirror_control_requires_explicit_consent_and_valid_boolean():
    service = DeviceMirrorService(FakeConnectivity())
    identity = {"actor": "technician-1", "role": "technician"}
    with pytest.raises(ValueError, match="explicit control consent"):
        service.control(identity, {"serial": "M13-USB", "enabled": True})
    with pytest.raises(ValueError, match="boolean"):
        service.control(identity, {"serial": "M13-USB", "enabled": "yes", "consent": True})
