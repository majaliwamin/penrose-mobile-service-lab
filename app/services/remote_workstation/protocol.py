"""Penrose-owned wire protocol for the Phase 24 mirroring agent.

The agent and the workstation share one small, versioned frame format. Each
frame is an 18-byte big-endian header followed by a bounded payload::

    magic  b"PNR1"
    type   u8   1 hello, 2 config, 3 video, 4 stats, 5 bye, 0x10 control
    flags  u8   bit 0 key frame, bit 1 codec config
    pts    u64  device presentation timestamp in microseconds
    length u32  payload length

The protocol is deliberately minimal: it carries presentation metadata and
opaque H.264 access units. It never carries credentials, pairing codes or
device serials, and the reader rejects truncated or oversized frames before
allocating their buffers.
"""

from __future__ import annotations

import hashlib
import json
import secrets
import struct

MAGIC = b"PNR1"
PROTOCOL = "penrose-mirror/1"

TYPE_HELLO = 1
TYPE_CONFIG = 2
TYPE_VIDEO = 3
TYPE_STATS = 4
TYPE_BYE = 5
TYPE_CONTROL = 0x10

FRAME_KEY = 1
FRAME_CODEC_CONFIG = 2

HEADER = struct.Struct("!4sBBQI")
HEADER_SIZE = HEADER.size
MAX_PAYLOAD = 16 * 1024 * 1024
MAX_METADATA = 64 * 1024
MAX_BUFFER = 48 * 1024 * 1024

CODECS = {"h264", "h265"}
INPUT_OPS = {"tap", "longpress", "swipe", "scroll", "key", "text", "power"}


class ProtocolError(ValueError):
    """Malformed, truncated or unsupported agent data."""


def token_digest(token) -> str:
    """Return the SHA-256 digest used to bind a stream to its session."""
    return hashlib.sha256(str(token or "").encode("utf-8")).hexdigest()


def token_matches(expected_token, presented_digest) -> bool:
    expected = token_digest(expected_token)
    return secrets.compare_digest(expected, str(presented_digest or ""))


def encode_frame(kind, payload=b"", *, flags=0, pts_us=0):
    """Encode one protocol frame with strict type and size validation."""
    if not isinstance(kind, int) or kind < 0 or kind > 255:
        raise ProtocolError("frame type must be an unsigned byte")
    if not isinstance(payload, (bytes, bytearray, memoryview)):
        raise ProtocolError("frame payload must be bytes")
    payload = bytes(payload)
    if len(payload) > MAX_PAYLOAD:
        raise ProtocolError("frame payload exceeds the protocol limit")
    return HEADER.pack(MAGIC, kind, int(flags) & 0xFF, int(pts_us), len(payload)) + payload


def encode_json(kind, value, *, flags=0, pts_us=0):
    payload = json.dumps(value, separators=(",", ":"), sort_keys=True).encode("utf-8")
    if len(payload) > MAX_METADATA:
        raise ProtocolError("metadata payload exceeds the protocol limit")
    return encode_frame(kind, payload, flags=flags, pts_us=pts_us)


class FrameReader:
    """Incremental, bounded reader for one protocol stream."""

    def __init__(self, max_payload=MAX_PAYLOAD):
        self._buffer = bytearray()
        self._max_payload = int(max_payload)

    @property
    def buffered(self) -> int:
        return len(self._buffer)

    def feed(self, chunk):
        if not chunk:
            return b""
        self._buffer.extend(chunk)
        if len(self._buffer) > MAX_BUFFER:
            self._buffer.clear()
            raise ProtocolError("stream buffer exceeded the protocol limit")
        return b""

    def next_frame(self):
        """Return ``(type, flags, pts_us, payload)`` or ``None`` if incomplete."""
        if len(self._buffer) < HEADER_SIZE:
            return None
        magic, kind, flags, pts_us, length = HEADER.unpack_from(self._buffer, 0)
        if magic != MAGIC:
            self._buffer.clear()
            raise ProtocolError("stream magic does not match the Penrose protocol")
        if length > self._max_payload:
            self._buffer.clear()
            raise ProtocolError("declared payload exceeds the protocol limit")
        total = HEADER_SIZE + length
        if len(self._buffer) < total:
            return None
        payload = bytes(self._buffer[HEADER_SIZE:total])
        del self._buffer[:total]
        return kind, flags, pts_us, payload

    def frames(self):
        while True:
            frame = self.next_frame()
            if frame is None:
                return
            yield frame


def parse_json(payload, *, limit=MAX_METADATA):
    if len(payload) > limit:
        raise ProtocolError("metadata payload exceeds the protocol limit")
    try:
        value = json.loads(payload.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ProtocolError("metadata payload is not valid JSON") from exc
    if not isinstance(value, dict):
        raise ProtocolError("metadata payload must be a JSON object")
    return value


def _bounded_int(value, low, high, label):
    try:
        number = int(value)
    except (TypeError, ValueError) as exc:
        raise ProtocolError(f"{label} must be an integer") from exc
    if number < low or number > high:
        raise ProtocolError(f"{label} is outside the supported range")
    return number


def parse_hello(payload):
    """Validate the agent's hello message and return a normalised dict."""
    message = parse_json(payload)
    version = str(message.get("protocol") or "")
    if version != PROTOCOL:
        raise ProtocolError("agent protocol version is not supported")
    codec = str(message.get("codec") or "").lower()
    if codec not in CODECS:
        raise ProtocolError("agent codec is not supported")
    result = {
        "protocol": version,
        "codec": codec,
        "width": _bounded_int(message.get("width"), 16, 16384, "width"),
        "height": _bounded_int(message.get("height"), 16, 16384, "height"),
        "panel_width": _bounded_int(
            message.get("panel_width", message.get("width")),
            16, 16384, "panel_width",
        ),
        "panel_height": _bounded_int(
            message.get("panel_height", message.get("height")),
            16, 16384, "panel_height",
        ),
        "rotation": _bounded_int(message.get("rotation", 0), 0, 3, "rotation"),
        "density": _bounded_int(message.get("density", 0), 0, 2000, "density"),
        "agent_version": str(message.get("agent_version") or "")[:40],
        "token_digest": str(message.get("token_digest") or "")[:128],
        "session_id": str(message.get("session_id") or "")[:80],
        "model": str(message.get("model") or "")[:80],
        "manufacturer": str(message.get("manufacturer") or "")[:80],
        "android": str(message.get("android") or "")[:20],
        "brand": str(message.get("brand") or "")[:80],
        "device": str(message.get("device") or "")[:80],
        "product": str(message.get("product") or "")[:80],
        "board": str(message.get("board") or "")[:80],
        "hardware": str(message.get("hardware") or "")[:80],
        "build_id": str(message.get("build_id") or "")[:80],
    }
    return result


def control_message(op, **fields):
    if op not in {
        "sync", "set_bitrate", "set_frame_rate", "request_keyframe", "stop",
        "ping",
    }:
        raise ProtocolError(f"unsupported control operation: {op}")
    payload = {"op": op}
    payload.update(fields)
    return encode_json(TYPE_CONTROL, payload)


def parse_control(payload):
    message = parse_json(payload)
    if message.get("op") not in {
        "sync", "pong", "keyframe", "bitrate", "frame_rate", "bye", "error",
        "ready",
    }:
        raise ProtocolError("unsupported control response")
    return message


__all__ = [
    "CODECS",
    "FRAME_CODEC_CONFIG",
    "FRAME_KEY",
    "HEADER_SIZE",
    "MAGIC",
    "MAX_PAYLOAD",
    "PROTOCOL",
    "TYPE_BYE",
    "TYPE_CONFIG",
    "TYPE_CONTROL",
    "TYPE_HELLO",
    "TYPE_STATS",
    "TYPE_VIDEO",
    "FrameReader",
    "ProtocolError",
    "control_message",
    "encode_frame",
    "encode_json",
    "parse_control",
    "parse_hello",
    "parse_json",
    "token_digest",
    "token_matches",
]
