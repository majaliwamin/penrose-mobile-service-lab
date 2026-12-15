"""Authenticated LAN socket rendezvous for QR-enrolled remote sessions.

The listener only transports bytes. MirrorStream remains responsible for validating
the Penrose protocol hello and the session-token digest before a session is trusted.
"""
from __future__ import annotations

import ipaddress
import socket
import threading
import time
from collections.abc import Callable


class LanListenerError(RuntimeError):
    """The LAN rendezvous listener could not be started or accepted."""


class LanStreamListener:
    """Accept LAN connections until one handshake succeeds or the listener expires.

    The callback returns ``True`` only when it adopted the socket into a verified
    stream. Any other result (including an exception) closes that socket and the
    listener keeps waiting, so one stray or failed client cannot block the real
    handset while the QR code is still valid.
    """

    def __init__(self, on_socket: Callable[[socket.socket], bool | None], *,
                 host: str = "0.0.0.0", port: int = 0, backlog: int = 4,
                 deadline: float | None = None):
        self._on_socket = on_socket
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


__all__ = ["LanListenerError", "LanStreamListener", "lan_addresses"]
