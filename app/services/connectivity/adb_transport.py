"""Penrose-owned ADB TCP wire protocol primitives.

This module speaks ADB packet framing directly; it never invokes adb.exe.
Authentication signing is injected so private keys remain with the local
Penrose Device Engine. USB, wireless-debugging TLS pairing, ADB multiplexed
streams and capture-server startup are separate unfinished stages.
"""
from __future__ import annotations

import socket
import struct
from collections.abc import Callable
from dataclasses import dataclass

ADB_VERSION = 0x01000001
ADB_MAX_PAYLOAD = 1024 * 1024
ADB_CNXN = int.from_bytes(b"CNXN", "little")
ADB_AUTH = int.from_bytes(b"AUTH", "little")
AUTH_TOKEN = 1
AUTH_SIGNATURE = 2
AUTH_RSA_PUBLIC_KEY = 3


class ADBProtocolError(ValueError):
    """Malformed or unexpected ADB wire-protocol data."""


class ADBAuthenticationRequired(ADBProtocolError):
    """The device requires a signer or user-approved key authorisation."""


@dataclass(frozen=True)
class ADBPacket:
    command: int
    arg0: int
    arg1: int
    payload: bytes = b""

    def encode(self) -> bytes:
        if len(self.payload) > ADB_MAX_PAYLOAD:
            raise ADBProtocolError("ADB payload exceeds the 1 MiB protocol limit.")
        checksum = sum(self.payload) & 0xFFFFFFFF
        return struct.pack(
            "<6I", self.command, self.arg0, self.arg1,
            len(self.payload), checksum, self.command ^ 0xFFFFFFFF,
        ) + self.payload

    @classmethod
    def decode_from(cls, header: bytes, payload: bytes) -> ADBPacket:
        if len(header) != 24:
            raise ADBProtocolError("ADB packet header must be exactly 24 bytes.")
        command, arg0, arg1, length, checksum, magic = struct.unpack("<6I", header)
        if magic != (command ^ 0xFFFFFFFF):
            raise ADBProtocolError("ADB packet command magic is invalid.")
        if length > ADB_MAX_PAYLOAD:
            raise ADBProtocolError("ADB packet length exceeds the 1 MiB limit.")
        if len(payload) != length:
            raise ADBProtocolError("ADB packet payload length does not match its header.")
        if (sum(payload) & 0xFFFFFFFF) != checksum:
            raise ADBProtocolError("ADB packet checksum validation failed.")
        return cls(command, arg0, arg1, payload)


def _recv_exact(sock, size: int) -> bytes:
    data = bytearray()
    while len(data) < size:
        chunk = sock.recv(size - len(data))
        if not chunk:
            raise ADBProtocolError("ADB connection closed during a packet.")
        data.extend(chunk)
    return bytes(data)


class ADBTCPTransport:
    """Authenticated ADB host connection over a reachable TCP endpoint.

    signer receives the 20-byte AUTH_TOKEN and returns RSA signature bytes.
    public_key_payload optionally returns the ADB-formatted public key payload
    after a signature attempt is rejected. This class stores no key material.
    """

    def __init__(
        self,
        *,
        timeout: float = 8.0,
        connector: Callable = socket.create_connection,
        signer: Callable[[bytes], bytes] | None = None,
        public_key_payload: Callable[[], bytes] | None = None,
    ):
        if not 1 <= float(timeout) <= 60:
            raise ValueError("timeout must be between 1 and 60 seconds")
        self.timeout = float(timeout)
        self.connector = connector
        self.signer = signer
        self.public_key_payload = public_key_payload
        self.socket = None
        self.max_payload = ADB_MAX_PAYLOAD
        self.connected = False

    def _send(self, packet: ADBPacket) -> None:
        if self.socket is None:
            raise ADBProtocolError("ADB transport is not connected.")
        self.socket.sendall(packet.encode())

    def _receive(self) -> ADBPacket:
        if self.socket is None:
            raise ADBProtocolError("ADB transport is not connected.")
        header = _recv_exact(self.socket, 24)
        _cmd, _a0, _a1, length, _sum, _magic = struct.unpack("<6I", header)
        if length > min(self.max_payload, ADB_MAX_PAYLOAD):
            raise ADBProtocolError("ADB peer announced an oversized packet.")
        payload = _recv_exact(self.socket, length) if length else b""
        return ADBPacket.decode_from(header, payload)

    def connect(self, host: str, port: int = 5555) -> dict:
        if not isinstance(host, str) or not host.strip() or len(host) > 253:
            raise ValueError("A valid ADB host is required.")
        if isinstance(port, bool) or not isinstance(port, int) or not 1 <= port <= 65535:
            raise ValueError("ADB port must be between 1 and 65535.")
        if self.socket is not None:
            raise ADBProtocolError("ADB transport is already open.")
        self.socket = self.connector((host, port), timeout=self.timeout)
        try:
            self.socket.settimeout(self.timeout)
            banner = b"host::features=shell_v2,cmd,stat_v2,ls_v2;\\x00"
            self._send(ADBPacket(ADB_CNXN, ADB_VERSION, ADB_MAX_PAYLOAD, banner))
            auth_attempts = 0
            public_key_sent = False
            while True:
                packet = self._receive()
                if packet.command == ADB_CNXN:
                    self.max_payload = min(max(packet.arg1, 4096), ADB_MAX_PAYLOAD)
                    self.connected = True
                    return {
                        "status": "connected",
                        "transport": "adb_tcp",
                        "authenticated": True,
                        "max_payload": self.max_payload,
                    }
                if packet.command != ADB_AUTH or packet.arg0 != AUTH_TOKEN:
                    raise ADBProtocolError("Unexpected ADB response during connection negotiation.")
                auth_attempts += 1
                if auth_attempts == 1 and self.signer is not None:
                    signature = self.signer(packet.payload)
                    if not isinstance(signature, bytes) or not signature or len(signature) > 4096:
                        raise ADBAuthenticationRequired("Configured signer returned an invalid signature.")
                    self._send(ADBPacket(ADB_AUTH, AUTH_SIGNATURE, 0, signature))
                    continue
                if auth_attempts == 2 and self.public_key_payload is not None and not public_key_sent:
                    key_payload = self.public_key_payload()
                    if not isinstance(key_payload, bytes) or not key_payload or len(key_payload) > 4096:
                        raise ADBAuthenticationRequired("Configured public key payload is invalid.")
                    self._send(ADBPacket(ADB_AUTH, AUTH_RSA_PUBLIC_KEY, 0, key_payload))
                    public_key_sent = True
                    continue
                raise ADBAuthenticationRequired(
                    "Android has not authorised this Penrose host key. Confirm the phone's "
                    "authorisation prompt, then reconnect."
                )
        except Exception:
            self.close()
            raise

    def close(self) -> None:
        sock, self.socket = self.socket, None
        self.connected = False
        if sock is not None:
            try:
                sock.close()
            except OSError:
                pass


__all__ = [
    "ADB_MAX_PAYLOAD",
    "ADB_VERSION",
    "ADBAuthenticationRequired",
    "ADBPacket",
    "ADBProtocolError",
    "ADBTCPTransport",
]
