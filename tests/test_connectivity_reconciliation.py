from app.services.connectivity.models import DeviceEndpoint
from app.services.connectivity.service import ConnectivityWorkspaceService


def endpoint(serial, transport="usb_adb"):
    return DeviceEndpoint(
        serial=serial,
        transport=transport,
        connection_state="authorized",
        endpoint=serial,
        discovery_source="test",
        capabilities={"adb_shell": True},
    )


def service_with(*items):
    service = ConnectivityWorkspaceService.__new__(ConnectivityWorkspaceService)
    service.endpoints = {(item.transport, item.serial): item for item in items}
    return service


def test_successful_snapshot_removes_disconnected_usb_devices():
    old = endpoint("OLD-SERIAL")
    service = service_with(old)
    current = endpoint("NEW-SERIAL")

    service._replace_snapshot({"usb_adb", "usb_fastboot", "wifi_adb"}, [current])

    assert list(service.endpoints) == [("usb_adb", "NEW-SERIAL")]
    assert service.endpoints[("usb_adb", "NEW-SERIAL")].connection_state == "authorized"


def test_failed_snapshot_retains_last_known_devices_as_stale():
    old = endpoint("OLD-SERIAL")
    service = service_with(old)

    service._mark_snapshot_stale({"usb_adb", "usb_fastboot", "wifi_adb"})

    retained = service.endpoints[("usb_adb", "OLD-SERIAL")]
    assert retained.connection_state == "authorized"
    assert retained.confidence == "low"
    assert any("may be stale" in note for note in retained.notes)


def test_snapshot_replacement_does_not_remove_other_transports():
    usb = endpoint("USB-SERIAL")
    wifi = endpoint("192.0.2.10:5555", "wifi_adb")
    service = service_with(usb, wifi)

    service._replace_snapshot({"usb_adb"}, [])

    assert ("usb_adb", "USB-SERIAL") not in service.endpoints
    assert ("wifi_adb", "192.0.2.10:5555") in service.endpoints
