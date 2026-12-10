"""Tests for the Penrose live encoded-video capture pipeline."""

import threading
from io import BytesIO

import pytest

from app.services.connectivity.native_video_capture import NativeVideoCapturePipeline
from app.services.connectivity.penrose_mirror_protocol import (
    EncodedVideoPacket,
    MirrorProtocolError,
)


def u32(value):
    return value.to_bytes(4, "big")


def u64(value):
    return value.to_bytes(8, "big")


def session(width=1080, height=2400):
    return u32(0x80000000) + u32(width) + u32(height)


def packet(payload, *, pts=123456, config=False, key=False):
    flags = pts | ((1 << 62) if config else 0) | ((1 << 61) if key else 0)
    return u64(flags) + u32(len(payload)) + payload


def test_pipeline_forwards_real_encoded_packets_and_reports_stats():
    stream = BytesIO(
        b"h264" + session() + packet(b"codec-data", config=True)
        + packet(b"frame-1", key=True) + packet(b"frame-2")
    )
    headers = []
    metadata_updates = []
    packets = []
    pipeline = NativeVideoCapturePipeline()

    # Stop after the final expected packet, without requiring a synthetic frame.
    def receive(item):
        packets.append(item)
        if len(packets) == 3:
            pipeline.stop()

    # A stop request is checked between reads; the stream contains three packets.
    stats = pipeline.run(
        stream,
        on_header=lambda header, metadata: headers.append((header, metadata)),
        on_metadata=metadata_updates.append,
        on_packet=receive,
    )

    assert headers[0][0].codec == "h264"
    assert metadata_updates == []
    assert [item.payload for item in packets] == [b"codec-data", b"frame-1", b"frame-2"]
    assert all(isinstance(item, EncodedVideoPacket) for item in packets)
    assert stats.packets_received == 3
    assert stats.payload_bytes == len(b"codec-dataframe-1frame-2")
    assert stats.codec_config_packets == 1
    assert stats.key_frames == 1
    assert stats.stopped is True
    assert pipeline.running is False


def test_pipeline_reports_resolution_changes():
    stream = BytesIO(b"h264" + session() + session(720, 1600) + packet(b"frame"))
    updates = []
    packets = []
    pipeline = NativeVideoCapturePipeline()

    def receive(item):
        packets.append(item)
        pipeline.stop()

    stats = pipeline.run(
        stream,
        on_header=lambda *_: None,
        on_metadata=updates.append,
        on_packet=receive,
    )
    assert len(updates) == 1
    assert (stats.width, stats.height) == (720, 1600)


def test_pipeline_rejects_oversized_packets_and_resets_running_state():
    stream = BytesIO(b"h264" + session() + u64(1) + u32(1024))
    pipeline = NativeVideoCapturePipeline(max_packet_bytes=512)
    with pytest.raises(MirrorProtocolError, match="exceeds"):
        pipeline.run(
            stream,
            on_header=lambda *_: None,
            on_metadata=lambda *_: None,
            on_packet=lambda *_: None,
        )
    assert pipeline.running is False


def test_pipeline_honours_pre_requested_stop_after_stream_header():
    stop_event = threading.Event()
    stop_event.set()
    stream = BytesIO(b"h264" + session())
    pipeline = NativeVideoCapturePipeline()
    stats = pipeline.run(
        stream,
        on_header=lambda *_: None,
        on_metadata=lambda *_: None,
        on_packet=lambda *_: None,
        stop_event=stop_event,
    )
    assert stats.packets_received == 0
    assert stats.stopped is True
