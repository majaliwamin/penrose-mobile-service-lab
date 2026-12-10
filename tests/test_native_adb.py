"""Unit tests for Penrose's in-process ADB transport adapter."""

import pytest

from app.services.connectivity.native_adb import (
    NativeADBConnectionError,
    NativeADBTransport,
)


class FakeDevice:
    def __init__(self, **kwargs):
        self.kwargs = kwargs
        self.closed = False
        self.commands = []
        self.transfers = []

    def connect(self, **kwargs):
        self.connect_kwargs = kwargs

    def shell(self, command, **kwargs):
        self.commands.append((command, kwargs))
        return "ok"

    def push(self, content, destination, **kwargs):
        self.transfers.append((content.read(), destination, kwargs))

    def close(self):
        self.closed = True


def test_connects_to_explicit_usb_serial_without_external_process():
    made = []
    def factory(**kwargs):
        device = FakeDevice(**kwargs)
        made.append(device)
        return device

    signer = object()
    transport = NativeADBTransport(usb_device_factory=factory)
    result = transport.connect_usb("USB-123", rsa_keys=[signer])
    assert result.success is True
    assert result.transport == "usb_adb"
    assert made[0].kwargs["serial"] == "USB-123"
    assert made[0].connect_kwargs["rsa_keys"] == [signer]
    assert transport.connected is True


def test_rejects_second_connection_until_closed():
    transport = NativeADBTransport(usb_device_factory=FakeDevice)
    transport.connect_usb("USB-123", rsa_keys=[])
    with pytest.raises(NativeADBConnectionError, match="already owns"):
        transport.connect_usb("USB-456", rsa_keys=[])


def test_shell_requires_connected_transport_and_bounds_command():
    transport = NativeADBTransport(usb_device_factory=FakeDevice)
    with pytest.raises(NativeADBConnectionError, match="No native ADB"):
        transport.shell("getprop")
    transport.connect_usb("USB-123", rsa_keys=[])
    assert transport.shell("getprop ro.product.model") == "ok"
    with pytest.raises(ValueError):
        transport.shell("x" * 4097)


def test_payload_transfer_is_limited_to_penrose_staging_paths():
    transport = NativeADBTransport(usb_device_factory=FakeDevice)
    transport.connect_usb("USB-123", rsa_keys=[])
    assert transport.push_bytes(b"payload", "/data/local/tmp/penrose-server.jar")["success"]
    with pytest.raises(ValueError, match="approved"):
        transport.push_bytes(b"payload", "/sdcard/anything")


def test_close_releases_transport():
    made = []
    def factory(**kwargs):
        device = FakeDevice(**kwargs)
        made.append(device)
        return device
    transport = NativeADBTransport(usb_device_factory=factory)
    transport.connect_usb("USB-123", rsa_keys=[])
    assert transport.close()["closed"] is True
    assert made[0].closed is True
    assert transport.connected is False
