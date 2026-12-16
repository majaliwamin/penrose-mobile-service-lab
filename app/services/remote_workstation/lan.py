"""Authenticated LAN socket rendezvous for QR-enrolled remote sessions.

The listener only transports bytes. MirrorStream remains responsible for validating
the Penrose protocol hello and the session-token digest before a session is trusted.
Each enrollment uses TLS with a short-lived self-signed certificate. The agent
pins the SHA-256 certificate fingerprint carried in the QR code.
"""
from __future__ import annotations

import hashlib
import ipaddress
import os
import socket
import ssl
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path


class LanListenerError(RuntimeError):
    """The LAN rendezvous listener could not be started or accepted."""


@dataclass(frozen=True)
class LanCertificate:
    """Ephemeral self-signed certificate for one LAN enrollment."""

    cert_pem: bytes
    key_pem: bytes
    fingerprint: str

    def server_context(self) -> ssl.SSLContext:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.options |= ssl.OP_NO_COMPRESSION
        with tempfile.TemporaryDirectory(prefix="penrose-lan-tls-") as folder:
            cert_path = Path(folder) / "cert.pem"
            key_path = Path(folder) / "key.pem"
            cert_path.write_bytes(self.cert_pem)
            key_path.write_bytes(self.key_pem)
            for path in (cert_path, key_path):
                try:
                    os.chmod(path, 0o600)
                except OSError:
                    pass
            context.load_cert_chain(str(cert_path), str(key_path))
        return context


def create_lan_certificate(common_name: str = "penrose-workstation") -> LanCertificate:
    """Create a short-lived self-signed ECDSA certificate for one listener."""
    try:
        from cryptography import x509
        from cryptography.hazmat.primitives import hashes, serialization
        from cryptography.hazmat.primitives.asymmetric import ec
        from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
    except ImportError as exc:
        raise LanListenerError(
            "TLS support for the QR LAN connection needs the cryptography package"
        ) from exc
    key = ec.generate_private_key(ec.SECP256R1())
    now = datetime.now(UTC)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, common_name)])
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=1))
        .add_extension(
            x509.SubjectAlternativeName([x509.DNSName(common_name)]),
            critical=False,
        )
        .add_extension(
            x509.BasicConstraints(ca=False, path_length=None), critical=True
        )
        .add_extension(
            x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False
        )
        .sign(key, hashes.SHA256())
    )
    cert_pem = certificate.public_bytes(serialization.Encoding.PEM)
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    der = certificate.public_bytes(serialization.Encoding.DER)
    return LanCertificate(
        cert_pem=cert_pem,
        key_pem=key_pem,
        fingerprint=hashlib.sha256(der).hexdigest(),
    )


class LanStreamListener:
    """Accept LAN connections until one handshake succeeds or the listener expires.

    The callback returns ``True`` only when it adopted the socket into a verified
    stream. Any other result (including an exception) closes that socket and the
    listener keeps waiting, so one stray or failed client cannot block the real
    handset while the QR code is still valid. When an SSL context is supplied the
    listener terminates TLS before the callback, and a failed TLS handshake closes
    only that connection.
    """

    def __init__(self, on_socket: Callable[[socket.socket], bool | None], *,
                 host: str = "0.0.0.0", port: int = 0, backlog: int = 4,
                 deadline: float | None = None, ssl_context: ssl.SSLContext | None = None,
                 handshake_timeout: float = 10.0):
        self._on_socket = on_socket
        self._ssl_context = ssl_context
        self._handshake_timeout = max(0.5, float(handshake_timeout))
        self._server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            self._server.bind((host, int(port)))
            self._server.listen(max(1, int(backlog)))
            self._server.settimeout(0.5)
        except OSError:
            self._server.close()
            raise
        self.host, self.port = self._server.getsockname()[:2]
        self._deadline = None if deadline is None else time.monotonic() + float(deadline)
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._accept_loop, name="penrose-lan-rendezvous", daemon=True
        )
        self._thread.start()

    @property
    def alive(self) -> bool:
        return self._thread.is_alive()

    def _accept_loop(self):
        while not self._stop.is_set():
            if self._deadline is not None and time.monotonic() >= self._deadline:
                break
            try:
                connection, _address = self._server.accept()
            except TimeoutError:
                continue
            except OSError:
                break
            if self._stop.is_set():
                connection.close()
                break
            if self._ssl_context is not None:
                connection = self._wrap_tls(connection)
                if connection is None:
                    continue
                if self._stop.is_set():
                    connection.close()
                    break
            try:
                handled = bool(self._on_socket(connection))
            except (OSError, RuntimeError, ValueError, TypeError):
                handled = False
            if handled:
                break
            try:
                connection.close()
            except OSError:
                pass
        try:
            self._server.close()
        except OSError:
            pass

    def _wrap_tls(self, connection):
        try:
            connection.settimeout(self._handshake_timeout)
            wrapped = self._ssl_context.wrap_socket(connection, server_side=True)
            wrapped.settimeout(None)
            return wrapped
        except (OSError, ValueError):
            try:
                connection.close()
            except OSError:
                pass
            return None

    def close(self):
        self._stop.set()
        try:
            self._server.close()
        except OSError:
            pass
        if self._thread is not threading.current_thread():
            self._thread.join(timeout=1.0)


def lan_addresses() -> list[str]:
    """Return this computer's non-loopback IPv4 addresses for QR hints."""
    candidates: set[str] = set()
    try:
        for info in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET):
            candidates.add(str(info[4][0]))
    except OSError:
        pass
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        # A UDP connect sends no packet; it only asks the OS for the default route address.
        probe.connect(("192.0.2.1", 9))
        candidates.add(str(probe.getsockname()[0]))
    except OSError:
        pass
    finally:
        probe.close()
    usable = []
    for address in candidates:
        try:
            ip = ipaddress.ip_address(address)
        except ValueError:
            continue
        if ip.is_loopback or ip.is_link_local or ip.is_unspecified or ip.is_multicast:
            continue
        usable.append(address)
    return sorted(usable)


__all__ = [
    "LanCertificate",
    "LanListenerError",
    "LanStreamListener",
    "create_lan_certificate",
    "lan_addresses",
]
