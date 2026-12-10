"""Penrose parser for the scrcpy-derived Android video stream protocol.

This module parses the binary stream emitted by the Android capture server.
It does not decode video or claim to provide browser streaming; those are
separate host-engine stages. The reader is deliberately bounded and rejects
truncated or oversized packets before allocating their payload buffers.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import BinaryIO


SESSION_FLAG = 1 << 63
CONFIG_FLAG = 1 << 62
KEY_FRAME_FLAG = 1 << 61
PTS_MASK = (1 << 61) - 1
MAX_VIDEO_PACKET_BYTES = 32 * 1024 * 1024
MAX_VIDEO_DIMENSION = 16_384

VIDEO_CODECS = {
    b"h264": ("h264", "video/avc"),
    b"h265": ("h265", "video/hevc"),
    b"\x00av1": ("av1", "video/av01"),
    b"\x00vp8": ("vp8", "video/vp8"),
    b"\x00vp9": ("vp9", "video/vp9"),
}


class MirrorProtocolError(ValueError):
    """Malformed, unsupported or truncated mirroring stream data."""


@dataclass(frozen=True)
class VideoStreamHeader:
    codec: str
    mime_type: str


@dataclass(frozen=True)
class VideoSessionMetadata:
    width: int
    height: int
    resized: bool


@dataclass(frozen=True)
class EncodedVideoPacket:
    payload: bytes
    presentation_time_us: int
    codec_config: bool
    key_frame: bool


class ScrcpyVideoStreamReader:
    """Read one scrcpy video channel using the server's binary framing."""

    def __init__(self, stream: BinaryIO, *, max_packet_bytes=MAX_VIDEO_PACKET_BYTES):
        if not 1 <= int(max_packet_bytes) <= MAX_VIDEO_PACKET_BYTES:
            raise ValueError("max_packet_bytes must be between 1 and 32 MiB")
        self._stream = stream
        self.max_packet_bytes = int(max_packet_bytes)
        self.header: VideoStreamHeader | None = None
        self.session: VideoSessionMetadata | None = None

    def _read_exact(self, size: int) -> bytes:
        chunks = bytearray()
        while len(chunks) < size:
            chunk = self._stream.read(size - len(chunks))
            if not chunk:
                raise MirrorProtocolError(
                    f"Unexpected end of stream: needed {size} bytes, received {len(chunks)}."
                )
            chunks.extend(chunk)
        return bytes(chunks)

    @staticmethod
    def _parse_session(data: bytes) -> VideoSessionMetadata:
        flags = int.from_bytes(data[0:4], "big")
        if not flags & 0x80000000:
            raise MirrorProtocolError("Expected a video session metadata header.")
        if flags & 0x7FFFFFFE:
            raise MirrorProtocolError("Video session metadata contains unknown flags.")
        width = int.from_bytes(data[4:8], "big")
        height = int.from_bytes(data[8:12], "big")
        if not 1 <= width <= MAX_VIDEO_DIMENSION or not 1 <= height <= MAX_VIDEO_DIMENSION:
            raise MirrorProtocolError("Video dimensions are outside the supported bounds.")
        return VideoSessionMetadata(width=width, height=height, resized=bool(flags & 1))

    def read_header(self) -> tuple[VideoStreamHeader, VideoSessionMetadata]:
        if self.header is not None:
            raise MirrorProtocolError("The video stream header has already been read.")
        codec_id = self._read_exact(4)
        codec = VIDEO_CODECS.get(codec_id)
        if codec is None:
            raise MirrorProtocolError(f"Unsupported video codec identifier: {codec_id!r}.")
        self.header = VideoStreamHeader(codec=codec[0], mime_type=codec[1])
        self.session = self._parse_session(self._read_exact(12))
        return self.header, self.session

    def read_next(self) -> VideoSessionMetadata | EncodedVideoPacket:
        if self.header is None:
            raise MirrorProtocolError("Call read_header() before reading video packets.")
        frame_header = self._read_exact(12)
        first_word = int.from_bytes(frame_header[0:4], "big")
        if first_word & 0x80000000:
            self.session = self._parse_session(frame_header)
            return self.session

        pts_and_flags = int.from_bytes(frame_header[0:8], "big")
        packet_size = int.from_bytes(frame_header[8:12], "big")
        if packet_size < 1:
            raise MirrorProtocolError("Video packet length must be positive.")
        if packet_size > self.max_packet_bytes:
            raise MirrorProtocolError(
                f"Video packet length {packet_size} exceeds the configured limit."
            )
        return EncodedVideoPacket(
            payload=self._read_exact(packet_size),
            presentation_time_us=pts_and_flags & PTS_MASK,
            codec_config=bool(pts_and_flags & CONFIG_FLAG),
            key_frame=bool(pts_and_flags & KEY_FRAME_FLAG),
        )


__all__ = [
    "EncodedVideoPacket",
    "MirrorProtocolError",
    "ScrcpyVideoStreamReader",
    "VideoSessionMetadata",
    "VideoStreamHeader",
]
