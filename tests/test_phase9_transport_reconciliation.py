"""Phase 9 exact-identifier transport reconciliation tests."""

import json

from app.services.connectivity.models import DeviceEndpoint
from app.services.connectivity.service import ConnectivityWorkspaceService


def _service_with(*endpoints):
    service = object.__new__(ConnectivityWorkspaceService)
    service.endpoints = {
        (item.transport, item.serial): item for item in endpoints
    }
    return service


def test_reconciliation_groups_same_identifier_across_transports():
    usb = DeviceEndpoint(
        serial="SHARED-DEVICE-ID",
        transport="usb_adb",
        connection_state="authorized",
        endpoint="SHARED-DEVICE-ID",
        discovery_source="adb devices -l",
        properties={"model": "Galaxy M13"},
    )
    wifi = DeviceEndpoint(
        serial="SHARED-DEVICE-ID",
        transport="wifi_adb",
        connection_state="offline",
        endpoint="192.168.1.25:5555",
        discovery_source="adb devices -l",
        properties={"model": "Galaxy M13"},
    )

    result = _service_with(usb, wifi).transport_reconciliation()

    assert result["group_count"] == 1
    group = result["groups"][0]
    assert group["cross_transport_match"] is True
    assert group["transports"] == ["usb_adb", "wifi_adb"]
    assert group["connection_states"] == {
        "usb_adb": "authorized",
        "wifi_adb": "offline",
    }
    assert group["observation_count"] == 2
    assert group["identity_basis"] == "same_observed_identifier"
    assert "SHARED-DEVICE-ID" not in json.dumps(result)


def test_reconciliation_does_not_merge_different_serials_by_model_metadata():
    usb = DeviceEndpoint(
        serial="USB-SERIAL-ONE",
        transport="usb_adb",
        connection_state="authorized",
        endpoint="USB-SERIAL-ONE",
        discovery_source="adb devices -l",
        properties={"manufacturer": "Samsung", "model": "SM-M135FU"},
    )
    wifi = DeviceEndpoint(
        serial="192.168.1.25:5555",
        transport="wifi_adb",
        connection_state="authorized",
        endpoint="192.168.1.25:5555",
        discovery_source="adb devices -l",
        properties={"manufacturer": "Samsung", "model": "SM-M135FU"},
    )

    result = _service_with(usb, wifi).transport_reconciliation()

    assert result["group_count"] == 2
    assert all(not group["cross_transport_match"] for group in result["groups"])
    assert "model_metadata_candidates_are_not_merged" in result["policy"]
    assert "USB-SERIAL-ONE" not in json.dumps(result)


def test_reconciliation_preserves_each_transport_state_and_provenance():
    usb = DeviceEndpoint(
        serial="DEVICE-X",
        transport="usb_adb",
        connection_state="unauthorized",
        endpoint="DEVICE-X",
        discovery_source="adb devices -l",
        provenance="tool_observed",
        confidence="high",
    )
    wifi = DeviceEndpoint(
        serial="DEVICE-X",
        transport="wifi_adb",
        connection_state="authorized",
        endpoint="192.168.1.25:5555",
        discovery_source="adb connect",
        provenance="tool_observed",
        confidence="medium",
    )

    group = _service_with(usb, wifi).transport_reconciliation()["groups"][0]
    by_transport = {item["transport"]: item for item in group["observations"]}

    assert by_transport["usb_adb"]["connection_state"] == "unauthorized"
    assert by_transport["wifi_adb"]["connection_state"] == "authorized"
    assert by_transport["usb_adb"]["discovery_source"] == "adb devices -l"
    assert by_transport["wifi_adb"]["discovery_source"] == "adb connect"
