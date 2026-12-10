import struct

import pytest

from app.services.connectivity.adb_transport import (
    ADBAuthenticationRequired,
    ADBPacket,
    ADBProtocolError,
    ADBTCPTransport,
    ADB_AUTH,
    ADB_CNXN,
    AUTH_TOKEN,
)


class FakeSocket:
    def __init__(self, incoming=b""):
        self.incoming = bytearray(incoming)
        self.sent = []
        self.closed = False

    def settimeout(self, _timeout):
        pass

    def recv(self, size):
        chunk = bytes(self.incoming[:size])
        del self.incoming[:size]
        return chunk

    def sendall(self, data):
        self.sent.append(data)

    def close(self):
        self.closed = True


def packet(command, arg0=0, arg1=0, payload=b""):
    return ADBPacket(command, arg0, arg1, payload).encode()


def test_packet_round_trip_and_checksum_validation():
    original = ADBPacket(ADB_CNXN, 1, 4096, b"device::features=x\x00")
    encoded = original.encode()
    decoded = ADBPacket.decode_from(encoded[:24], encoded[24:])
    assert decoded == original
    corrupted = bytearray(encoded)
    corrupted[-1] ^= 0x01
    with pytest.raises(ADBProtocolError, match="checksum"):
        ADBPacket.decode_from(bytes(corrupted[:24]), bytes(corrupted[24:]))


def test_packet_rejects_invalid_magic_and_oversize():
    header = struct.pack("<6I", ADB_CNXN, 0, 0, 0, 0, 0)
    with pytest.raises(ADBProtocolError, match="magic"):
        ADBPacket.decode_from(header, b"")
    with pytest.raises(ADBProtocolError, match="limit"):
        ADBPacket(ADB_CNXN, 0, 0, b"x" * (1024 * 1024 + 1)).encode()


def test_tcp_transport_negotiates_connection_without_external_adb():
    peer = FakeSocket(packet(ADB_CNXN, 0x01000001, 65536, b"device::\x00"))
    transport = ADBTCPTransport(connector=lambda *_a, **_k: peer)
    result = transport.connect("127.0.0.1", 5555)
    assert result["status"] == "connected"
    assert result["authenticated"] is True
    assert result["max_payload"] == 65536
    assert len(peer.sent) == 1
    assert ADBPacket.decode_from(peer.sent[0][:24], peer.sent[0][24:]).command == ADB_CNXN
    transport.close()
    assert peer.closed is True


def test_auth_token_uses_injected_signer():
    token = b"t" * 20
    incoming = packet(ADB_AUTH, AUTH_TOKEN, 0, token) + packet(
        ADB_CNXN, 0x01000001, 4096, b"device::\x00"
    )
    peer = FakeSocket(incoming)
    transport = ADBTCPTransport(
        connector=lambda *_a, **_k: peer,
        signer=lambda value: b"signed:" + value,
    )
    assert transport.connect("phone.local")["authenticated"] is True
    signature = ADBPacket.decode_from(peer.sent[1][:24], peer.sent[1][24:])
    assert signature.command == ADB_AUTH
    assert signature.arg0 == 2
    assert signature.payload == b"signed:" + token


def test_auth_required_fails_closed_and_closes_socket():
    peer = FakeSocket(packet(ADB_AUTH, AUTH_TOKEN, 0, b"t" * 20))
    transport = ADBTCPTransport(connector=lambda *_a, **_k: peer)
    with pytest.raises(ADBAuthenticationRequired, match="authorised"):
        transport.connect("phone.local")
    assert peer.closed is True
    assert transport.connected is False
