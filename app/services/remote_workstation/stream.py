"""Host-side reader for Penrose's H.264 mirroring stream.

One :class:`MirrorStream` owns one TCP connection to the device agent (tunnelled
through ``adb forward``), validates the session token, tracks stream health and
publishes bounded video frames to browser consumers. It never decodes video and
never writes frames to disk by itself.
"""

from __future__ import annotations

import select
import socket
import threading
import time
from collections import deque

from .protocol import (
    FRAME_KEY,
    TYPE_BYE,
    TYPE_CONFIG,
    TYPE_CONTROL,
    TYPE_HELLO,
    TYPE_STATS,
    TYPE_VIDEO,
    FrameReader,
    ProtocolError,
    control_message,
    encode_frame,
    parse_control,
    parse_hello,
    parse_json,
    token_matches,
)


class StreamError(RuntimeError):
    """The mirroring stream is unavailable or failed."""


class MirrorStream:
    def __init__(self, port=None, token="", session_id="", *, queue_size=8,
                 connect_timeout=10.0, connected_socket=None):
        self.port = None if port is None else int(port)
        self.token = str(token)
        self.session_id = str(session_id)
        self.queue_size = max(2, int(queue_size))
        self.connect_timeout = float(connect_timeout)
        self._socket = connected_socket
        self._reader = FrameReader()
        self._thread = None
        self._stop = threading.Event()
        self._lock = threading.Lock()
        # TLS sockets cannot do a concurrent read and write on one SSL object.
        self._io_lock = threading.Lock()
        self._write_lock = threading.Lock()
        self._queue: deque[bytes] = deque()
        self._queue_cv = threading.Condition()
        self._hello = {}
        self._config = {}
        self._generation = 0
        self._frames = 0
        self._bytes = 0
        self._keyframes = 0
        self._dropped = 0
        self._reconnects = 0
        self._device_stats = {}
        self._last_frame_at = None
        self._window = deque()
        self._byte_window = deque()
        self._clock_offset_us = None
        self._last_latency_ms = None
        self._error = ""
        self._connected = False
        self._streaming = False

    # ----------------------------------------------------------------- public
    @property
    def generation(self) -> int:
        return self._generation

    def open(self, timeout=None):
        """Connect, read and validate the hello frame."""
        timeout = self.connect_timeout if timeout is None else float(timeout)
        sock = self._socket
        if sock is None:
            if self.port is None:
                raise StreamError("no device socket or ADB-forward port was supplied")
            try:
                sock = socket.create_connection(("127.0.0.1", self.port), timeout)
            except OSError as exc:
                raise StreamError(
                    f"the device stream is not reachable: {type(exc).__name__}"
                ) from exc
            self._socket = sock
        try:
            sock.settimeout(0.2)
        except OSError as exc:
            self.close()
            raise StreamError("the accepted device socket is unavailable") from exc
        deadline = time.monotonic() + timeout
        hello = None
        while time.monotonic() < deadline:
            try:
                chunk = self._recv(sock, 65536)
            except TimeoutError:
                continue
            except OSError as exc:
                raise StreamError(
                    f"the device stream closed during handshake: {type(exc).__name__}"
                ) from exc
            if not chunk:
                raise StreamError("the device closed the stream during handshake")
            self._reader.feed(chunk)
            frame = self._reader.next_frame()
            while frame is not None and hello is None:
                kind, _flags, _pts, payload = frame
                if kind == TYPE_HELLO:
                    hello = parse_hello(payload)
                frame = self._reader.next_frame()
            if hello is not None:
                break
        if hello is None:
            raise StreamError("the device agent did not send a protocol handshake")
        if not token_matches(self.token, hello.get("token_digest")):
            self.close()
            raise StreamError("the device stream token did not match this session")
        if hello.get("session_id") != self.session_id:
            self.close()
            raise StreamError("the device stream identified a different session")
        self._hello = dict(hello)
        self._config = {
            "width": hello["width"],
            "height": hello["height"],
            "rotation": hello["rotation"],
            "codec": hello["codec"],
        }
        self._connected = True
        self._sync_clock()
        self._thread = threading.Thread(
            target=self._read_loop, name=f"penrose-stream-{self.session_id}",
            daemon=True,
        )
        self._thread.start()
        return dict(hello)

    def get(self, timeout=1.0):
        """Return the next wire frame or ``None`` when the timeout expires."""
        with self._queue_cv:
            if not self._queue:
                self._queue_cv.wait(timeout)
            if self._queue:
                return self._queue.popleft()
        return None

    def health(self) -> dict:
        now = time.monotonic()
        with self._lock:
            frames = self._frames
            elapsed = 1.0
            if self._window:
                elapsed = max(0.25, now - self._window[0][0])
                recent = [
                    stamp for stamp in self._window if now - stamp[0] <= 1.0
                ]
                fps = len(recent) / max(0.25, min(1.0, elapsed))
            else:
                fps = 0.0
            bitrate = 0.0
            if self._byte_window:
                span = max(0.25, now - self._byte_window[0][0])
                recent_bytes = sum(size for stamp, size in self._byte_window)
                bitrate = (recent_bytes * 8) / span
            latency = self._last_latency_ms
            return {
                "connected": self._connected,
                "streaming": self._streaming,
                "codec": self._config.get("codec") or self._hello.get("codec"),
                "width": self._config.get("width"),
                "height": self._config.get("height"),
                "rotation": self._config.get("rotation"),
                "generation": self._generation,
                "frames_received": frames,
                "keyframes": self._keyframes,
                "fps": round(min(fps, 120.0), 1),
                "bitrate_kbps": round(bitrate / 1000, 1),
                "dropped_frames": self._dropped,
                "queue_depth": len(self._queue),
                "decode_queue_hint": max(0, len(self._queue) - 1),
                "reconnects": self._reconnects,
                "latency_ms": None if latency is None else round(latency, 1),
                "device_stats": dict(self._device_stats),
                "last_frame_at": self._last_frame_at,
                "last_error": self._error,
                "agent": {
                    "version": self._hello.get("agent_version"),
                    "model": self._hello.get("model"),
                    "manufacturer": self._hello.get("manufacturer"),
                    "android": self._hello.get("android"),
                },
            }

    def send_control(self, op, **fields):
        sock = self._socket
        if sock is None:
            raise StreamError("the stream is not connected")
        payload = control_message(op, **fields)
        with self._write_lock:
            try:
                self._sendall(sock, payload)
            except OSError as exc:
                raise StreamError(
                    f"control channel is unavailable: {type(exc).__name__}"
                ) from exc

    def request_keyframe(self):
        self.send_control("request_keyframe")

    def set_bitrate(self, bitrate):
        self.send_control("set_bitrate", value=int(bitrate))

    def set_frame_rate(self, fps):
        self.send_control("set_frame_rate", value=int(fps))

    def close(self):
        self._stop.set()
        with self._queue_cv:
            self._queue.clear()
            self._queue_cv.notify_all()
        sock, self._socket = self._socket, None
        if sock is not None:
            with self._io_lock:
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                try:
                    sock.close()
                except OSError:
                    pass
        thread, self._thread = self._thread, None
        if thread and thread is not threading.current_thread():
            thread.join(timeout=2)
        self._connected = False
        self._streaming = False

    # ------------------------------------------------------------- internals
    @staticmethod
    def _readable(sock, timeout=0.2):
        """Wait for socket data without holding the shared TLS I/O lock."""
        pending = getattr(sock, "pending", None)
        if pending is not None:
            try:
                if pending():
                    return True
            except OSError:
                return True
        try:
            ready, _, _ = select.select([sock], [], [], timeout)
        except (OSError, ValueError):
            return True
        return bool(ready)

    def _recv(self, sock, size):
        with self._io_lock:
            return sock.recv(size)

    def _sendall(self, sock, data):
        with self._io_lock:
            sock.sendall(data)

    def _read_loop(self):
        try:
            self._pump()
        except StreamError as exc:
            self._error = str(exc)
        except ProtocolError as exc:
            self._error = f"protocol error: {exc}"
        except OSError as exc:
            self._error = f"stream socket error: {type(exc).__name__}"
        finally:
            self._connected = False
            self._streaming = False
            with self._queue_cv:
                self._queue_cv.notify_all()

    def _pump(self):
        sock = self._socket
        if sock is None:
            return
        while not self._stop.is_set():
            if not self._readable(sock):
                continue
            try:
                chunk = self._recv(sock, 65536)
            except TimeoutError:
                continue
            except (OSError, ValueError) as exc:
                if self._stop.is_set():
                    return
                raise StreamError(
                    f"stream socket closed: {type(exc).__name__}"
                ) from exc
            if not chunk:
                if not self._stop.is_set():
                    raise StreamError("the device agent closed the stream")
                return
            self._reader.feed(chunk)
            for kind, flags, pts_us, payload in self._reader.frames():
                self._handle_frame(kind, flags, pts_us, payload)

    def _handle_frame(self, kind, flags, pts_us, payload):
        now = time.monotonic()
        if kind == TYPE_VIDEO:
            self._record_video(now, payload, pts_us, flags)
        elif kind == TYPE_CONFIG:
            try:
                message = parse_json(payload)
            except ProtocolError:
                return
            with self._lock:
                changed = (
                    message.get("width") != self._config.get("width")
                    or message.get("height") != self._config.get("height")
                    or message.get("rotation") != self._config.get("rotation")
                )
                self._config.update({
                    "width": message.get("width", self._config.get("width")),
                    "height": message.get("height", self._config.get("height")),
                    "rotation": message.get(
                        "rotation", self._config.get("rotation")
                    ),
                    "codec": message.get("codec", self._config.get("codec")),
                })
                if changed:
                    self._generation += 1
                generation = self._generation
            self._publish(encode_frame(
                TYPE_CONFIG, payload, flags=flags, pts_us=pts_us,
            ), generation)
        elif kind == TYPE_STATS:
            try:
                self._device_stats = parse_json(payload)
            except ProtocolError:
                return
        elif kind == TYPE_CONTROL:
            try:
                message = parse_control(payload)
            except ProtocolError:
                return
            if message.get("op") == "error":
                raise StreamError(
                    "device agent reported: "
                    + str(message.get("detail") or "capture failure")[:200]
                )
            if message.get("op") == "bye":
                raise StreamError("the device agent ended the session")
            if message.get("op") == "pong" and "device_us" in message:
                try:
                    device_us = int(message["device_us"])
                except (TypeError, ValueError):
                    return
                self._clock_offset_us = device_us - int(now * 1_000_000)
        elif kind == TYPE_BYE:
            raise StreamError("the device agent ended the session")

    def _record_video(self, now, payload, pts_us, flags):
        latency = None
        if self._clock_offset_us is not None and pts_us:
            try:
                latency = (
                    int(now * 1_000_000) - self._clock_offset_us - int(pts_us)
                ) / 1000
                if latency < 0 or latency > 60_000:
                    latency = None
            except (TypeError, ValueError):
                latency = None
        with self._lock:
            self._frames += 1
            self._bytes += len(payload)
            self._window.append((now, len(payload)))
            self._byte_window.append((now, len(payload)))
            cutoff = now - 2.0
            while self._window and self._window[0][0] < cutoff:
                self._window.popleft()
            while self._byte_window and self._byte_window[0][0] < cutoff:
                self._byte_window.popleft()
            if flags & FRAME_KEY:
                self._keyframes += 1
            if latency is not None:
                self._last_latency_ms = latency
            self._last_frame_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
            self._streaming = True
            generation = self._generation
        self._publish(encode_frame(
            TYPE_VIDEO, payload, flags=flags, pts_us=pts_us,
        ), generation)

    def _publish(self, frame, generation):
        with self._queue_cv:
            while len(self._queue) >= self.queue_size:
                self._queue.popleft()
                self._dropped += 1
            self._queue.append(frame)
            self._queue_cv.notify_all()

    def _sync_clock(self):
        try:
            self.send_control("sync", host_us=int(time.monotonic() * 1_000_000))
        except StreamError:
            return

    def note_reconnect(self):
        with self._lock:
            self._reconnects += 1


__all__ = ["MirrorStream", "StreamError"]
