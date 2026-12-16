"""LAN socket adoption and authenticated hello checks for QR transport."""
import hashlib
import socket
import ssl
import threading

import pytest

from app.services.remote_workstation.protocol import TYPE_HELLO, encode_json
from app.services.remote_workstation.stream import MirrorStream, StreamError


def _hello(token, session_id="rs-lan-123"):
    import hashlib
    return {
        "protocol": "penrose-mirror/1",
        "codec": "h264",
        "width": 720,
        "height": 1280,
        "panel_width": 720,
        "panel_height": 1280,
        "rotation": 0,
        "density": 320,
        "token_digest": hashlib.sha256(token.encode()).hexdigest(),
        "session_id": session_id,
        "model": "Test Android",
        "manufacturer": "Penrose Test",
        "android": "15",
        "brand": "Example",
        "device": "phone_x",
        "product": "phone_x_global",
        "board": "board_x",
        "hardware": "soc_platform",
        "build_id": "BUILD-123",
    }


def test_mirror_stream_adopts_lan_socket_and_verifies_session():
    device, host = socket.socketpair()
    token = "a-session-token-that-is-long-enough"
    device.sendall(encode_json(TYPE_HELLO, _hello(token)))
    stream = MirrorStream(
        None, token, "rs-lan-123", connected_socket=host, connect_timeout=1
    )
    try:
        hello = stream.open(timeout=1)
        assert hello["model"] == "Test Android"
        assert hello["brand"] == "Example"
        assert hello["device"] == "phone_x"
        assert hello["product"] == "phone_x_global"
        assert hello["board"] == "board_x"
        assert hello["hardware"] == "soc_platform"
        assert hello["build_id"] == "BUILD-123"
        assert stream.health()["connected"] is True
    finally:
        stream.close()
        device.close()


def test_mirror_stream_rejects_wrong_session_even_with_valid_token():
    device, host = socket.socketpair()
    token = "a-session-token-that-is-long-enough"
    device.sendall(encode_json(TYPE_HELLO, _hello(token, "another-session")))
    stream = MirrorStream(
        None, token, "rs-lan-123", connected_socket=host, connect_timeout=1
    )
    try:
        with pytest.raises(StreamError, match="different session"):
            stream.open(timeout=1)
    finally:
        stream.close()
        device.close()


def test_lan_listener_accepts_one_socket_and_closes_cleanly():
    from app.services.remote_workstation.lan import LanStreamListener

    accepted = threading.Event()
    sockets = []

    def receive(connection):
        sockets.append(connection)
        accepted.set()

    listener = LanStreamListener(receive, host="127.0.0.1", port=0)
    client = socket.create_connection(("127.0.0.1", listener.port), timeout=1)
    try:
        assert accepted.wait(1)
        assert len(sockets) == 1
    finally:
        client.close()
        listener.close()
        for connection in sockets:
            connection.close()


def test_tls_listener_accepts_pinned_client_and_rejects_plaintext():
    from app.services.remote_workstation.lan import (
        LanStreamListener,
        create_lan_certificate,
    )

    certificate = create_lan_certificate()
    assert len(certificate.fingerprint) == 64
    accepted = threading.Event()
    sockets = []

    def receive(connection):
        sockets.append(connection)
        accepted.set()
        return True

    listener = LanStreamListener(
        receive, host="127.0.0.1", port=0,
        ssl_context=certificate.server_context(), handshake_timeout=2.0,
    )
    try:
        plain = socket.create_connection(("127.0.0.1", listener.port), timeout=2)
        plain.sendall(b"not a tls client")
        plain.settimeout(2)
        try:
            assert plain.recv(16) == b""
        except OSError:
            pass
        finally:
            plain.close()
        assert accepted.is_set() is False
        assert listener.alive is True

        client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
        client_context.check_hostname = False
        client_context.verify_mode = ssl.CERT_NONE
        raw = socket.create_connection(("127.0.0.1", listener.port), timeout=2)
        client = client_context.wrap_socket(
            raw, server_hostname="penrose-workstation"
        )
        try:
            der = client.getpeercert(binary_form=True)
            assert hashlib.sha256(der).hexdigest() == certificate.fingerprint
            assert accepted.wait(2)
            assert len(sockets) == 1
            assert isinstance(sockets[0], ssl.SSLSocket)
        finally:
            client.close()
    finally:
        listener.close()
        for connection in sockets:
            connection.close()
