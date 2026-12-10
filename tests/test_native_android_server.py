"""Tests for launching Penrose's source-built Android capture server."""

import hashlib

import pytest

from app.services.connectivity.native_android_server import (
    SERVER_DEVICE_PATH,
    NativeAndroidServerLauncher,
    NativeServerLaunchError,
)


class FakeStream:
    def __init__(self, marker=b"\x00"):
        self.buffer = bytearray(marker + b"Penrose Test Phone".ljust(64, b"\x00"))
        self.closed = False

    def read(self, size):
        value = bytes(self.buffer[:size])
        del self.buffer[:size]
        return value

    def close(self):
        self.closed = True


class FakeTransport:
    def __init__(self, *, pid="4321", marker=b"\x00"):
        self.pid = pid
        self.marker = marker
        self.pushes = []
        self.commands = []
        self.sockets = []
        self.stream = FakeStream(marker)

    def push_bytes(self, content, destination, *, timeout_s=30.0):
        self.pushes.append((content, destination, timeout_s))
        return {"success": True}

    def shell(self, command, *, timeout_s=10.0):
        self.commands.append((command, timeout_s))
        return self.pid

    def open_localabstract(self, socket_name, *, timeout_s=15.0):
        self.sockets.append((socket_name, timeout_s))
        return self.stream


def test_launches_pinned_server_and_opens_video_socket_view_only():
    payload = b"source-built-android-server-artifact"
    transport = FakeTransport()
    launcher = NativeAndroidServerLauncher(transport)
    session = launcher.start(
        payload,
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        scid=0x1234,
    )

    assert transport.pushes == [(payload, SERVER_DEVICE_PATH, 60.0)]
    assert session.process_id == 4321
    assert session.scid == 0x1234
    assert session.socket_name == "scrcpy_00001234"
    assert session.device_name == "Penrose Test Phone"
    assert transport.sockets[0][0] == "scrcpy_00001234"
    command = transport.commands[0][0]
    assert "com.genymobile.scrcpy.Server 5.0.1" in command
    assert "tunnel_forward=true" in command
    assert "video=true audio=false control=false" in command
    assert "send_dummy_byte=true" in command
    assert session.stream is transport.stream


def test_rejects_artifact_with_wrong_digest_before_device_io():
    transport = FakeTransport()
    with pytest.raises(NativeServerLaunchError, match="does not match"):
        NativeAndroidServerLauncher(transport).start(
            b"untrusted",
            expected_sha256="0" * 64,
        )
    assert transport.pushes == []
    assert transport.commands == []


def test_rejects_bad_process_id_and_does_not_open_socket():
    payload = b"server"
    transport = FakeTransport(pid="not-a-pid")
    with pytest.raises(NativeServerLaunchError, match="process ID"):
        NativeAndroidServerLauncher(transport).start(
            payload,
            expected_sha256=hashlib.sha256(payload).hexdigest(),
        )
    assert transport.sockets == []


def test_bad_startup_marker_kills_server_and_fails_closed():
    payload = b"server"
    transport = FakeTransport(marker=b"X")
    with pytest.raises(NativeServerLaunchError, match="startup marker"):
        NativeAndroidServerLauncher(transport).start(
            payload,
            expected_sha256=hashlib.sha256(payload).hexdigest(),
            scid=9,
        )
    assert len(transport.commands) == 2
    assert "kill 4321" in transport.commands[-1][0]


def test_session_close_closes_stream_and_stops_server():
    payload = b"server"
    transport = FakeTransport()
    session = NativeAndroidServerLauncher(transport).start(
        payload,
        expected_sha256=hashlib.sha256(payload).hexdigest(),
        scid=11,
    )
    assert session.close()["closed"] is True
    assert transport.stream.closed is True
    assert "kill 4321" in transport.commands[-1][0]
    assert session.close()["already_closed"] is True
