"""Authenticated LAN socket rendezvous for QR-enrolled remote sessions.

The listener only transports bytes. MirrorStream remains responsible for validating
the Penrose protocol hello and the session-token digest before a session is trusted.
"""
from __future__ import annotations

import socket
import threading
from collections.abc import Callable


class LanListenerError(RuntimeError):
    """The LAN rendezvous listener could not be started or accepted."""


class LanStreamListener:
    def __init__(self, on_socket: Callable[[socket.socket], None], *,
                 host: str = "0.0.0.0", port: int = 0, backlog: int = 1):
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
        self._stop = threading.Event()
        self._thread = threading.Thread(
            target=self._accept_loop, name="penrose-lan-rendezvous", daemon=True
        )
        self._thread.start()

    def _accept_loop(self):
        while not self._stop.is_set():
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
                self._on_socket(connection)
            except (OSError, RuntimeError, ValueError, TypeError):
                try:
                    connection.close()
                except OSError:
                    pass
                break
            break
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


__all__ = ["LanListenerError", "LanStreamListener"]
