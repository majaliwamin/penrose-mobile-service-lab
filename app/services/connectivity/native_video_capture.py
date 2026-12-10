"""Penrose live encoded-video capture pipeline.

The pipeline consumes the real byte stream from an already-authenticated
Android capture socket and forwards bounded encoded packets to a decoder
adapter. It does not fabricate frames, decode video, or expose a browser
stream by itself. Socket creation, Android server startup and WebRTC remain
separate host-engine responsibilities.
"""
from __future__ import annotations

import threading
from collections.abc import Callable
from dataclasses import dataclass
from typing import BinaryIO

from app.services.connectivity.penrose_mirror_protocol import (
    EncodedVideoPacket,
    MirrorProtocolError,
    ScrcpyVideoStreamReader,
    VideoSessionMetadata,
    VideoStreamHeader,
)


@dataclass(frozen=True)
class CaptureStats:
    codec: str
    mime_type: str
    width: int
    height: int
    packets_received: int
    payload_bytes: int
    codec_config_packets: int
    key_frames: int
    stopped: bool


class NativeVideoCapturePipeline:
    """Parse a real scrcpy-derived video stream and forward encoded packets.

    `on_packet` is the boundary to a Penrose-owned decoder. It must consume
    each packet promptly; the pipeline deliberately does not buffer or retain
    screen content. A caller stopping a blocked socket read must close the
    underlying stream from its owning transport thread.
    """

    def __init__(self, *, max_packet_bytes: int = 32 * 1024 * 1024):
        self.max_packet_bytes = max_packet_bytes
        self._running = threading.Event()

    @property
    def running(self) -> bool:
        return self._running.is_set()

    def stop(self) -> None:
        """Request stop between packets; close the socket to interrupt a read."""
        self._running.clear()

    def run(
        self,
        stream: BinaryIO,
        *,
        on_header: Callable[[VideoStreamHeader, VideoSessionMetadata], None],
        on_metadata: Callable[[VideoSessionMetadata], None],
        on_packet: Callable[[EncodedVideoPacket], None],
        stop_event: threading.Event | None = None,
    ) -> CaptureStats:
        """Consume one stream until stop is requested or the stream fails.

        Protocol errors and callback errors are intentionally propagated to
        the session owner, which is responsible for closing the socket and
        recording a structured diagnostic result.
        """
        if self.running:
            raise RuntimeError("This capture pipeline is already running.")
        reader = ScrcpyVideoStreamReader(stream, max_packet_bytes=self.max_packet_bytes)
        self._running.set()
        packets_received = 0
        payload_bytes = 0
        codec_config_packets = 0
        key_frames = 0
        stopped = False
        try:
            header, metadata = reader.read_header()
            on_header(header, metadata)
            current_metadata = metadata

            while self._running.is_set() and not (stop_event and stop_event.is_set()):
                item = reader.read_next()
                if isinstance(item, VideoSessionMetadata):
                    current_metadata = item
                    on_metadata(item)
                    continue

                on_packet(item)
                packets_received += 1
                payload_bytes += len(item.payload)
                codec_config_packets += int(item.codec_config)
                key_frames += int(item.key_frame)

            stopped = True
            return CaptureStats(
                codec=header.codec,
                mime_type=header.mime_type,
                width=current_metadata.width,
                height=current_metadata.height,
                packets_received=packets_received,
                payload_bytes=payload_bytes,
                codec_config_packets=codec_config_packets,
                key_frames=key_frames,
                stopped=stopped,
            )
        except MirrorProtocolError:
            raise
        finally:
            self._running.clear()


__all__ = ["CaptureStats", "NativeVideoCapturePipeline"]
