"""Unit tests for the multiplexed ADB localabstract video stream."""

import sys
from types import ModuleType, SimpleNamespace

import pytest

from app.services.connectivity.native_adb import (
    NativeADBConnectionError,
    NativeADBTransport,
)


class FakeADBMessage:
    def __init__(self, command, arg0, arg1):
        self.command = command
        self.arg0 = arg0
        self.arg1 = arg1


class FakeDevice:
    def __init__(self, **kwargs):
        self.responses = []
        self.sent = []
        self.closed = False
        self.adb_info = SimpleNamespace(local_id=7, remote_id=9)

    def connect(self, **kwargs):
        return True

    def _open(self, destination, transport_timeout_s, read_timeout_s, timeout_s):
        self.destination = destination
        return self.adb_info

    def _read_until(self, expected, adb_info):
        command, data = self.responses.pop(0)
        assert command in expected
        return command, data

    class IOManager:
        def __init__(self, outer):
            self.outer = outer

        def send(self, message, adb_info):
            self.outer.sent.append((message, adb_info))

    def _clse(self, adb_info):
        self.closed = True


def install_adb_shell_stubs(monkeypatch):
    constants = SimpleNamespace(CLSE=b"CLSE", WRTE=b"WRTE")
    package = ModuleType("adb_shell")
    package.__path__ = []
    package.constants = constants
    message_module = ModuleType("adb_shell.adb_message")
    message_module.AdbMessage = FakeADBMessage
    monkeypatch.setitem(sys.modules, "adb_shell", package)
    monkeypatch.setitem(sys.modules, "adb_shell.adb_message", message_module)
    return constants


def make_transport(monkeypatch):
    install_adb_shell_stubs(monkeypatch)
    devices = []

    def factory(**kwargs):
        device = FakeDevice(**kwargs)
        device._io_manager = FakeDevice.IOManager(device)
        devices.append(device)
        return device

    transport = NativeADBTransport(usb_device_factory=factory)
    transport.connect_usb("USB-123", rsa_keys=[])
    return transport, devices[0]


def test_open_localabstract_stream_reads_adb_write_packets(monkeypatch):
    transport, device = make_transport(monkeypatch)
    stream = transport.open_localabstract("scrcpy_00001234")
    assert device.destination == b"localabstract:scrcpy_00001234"

    device.responses = [
        (b"WRTE", b"abc"),
        (b"WRTE", b"def"),
        (b"CLSE", b""),
    ]
    assert stream.read(3) == b"abc"
    assert stream.read(3) == b"def"
    assert stream.read(1) == b""
    assert device.sent[-1][0].command == b"CLSE"


def test_open_localabstract_rejects_untrusted_socket_names(monkeypatch):
    transport, _device = make_transport(monkeypatch)
    with pytest.raises(ValueError, match="Penrose-generated"):
        transport.open_localabstract("scrcpy_00000001;id")


def test_close_closes_an_active_adb_stream(monkeypatch):
    transport, device = make_transport(monkeypatch)
    stream = transport.open_localabstract("scrcpy_00000001")
    stream.close()
    assert device.closed is True
