"""Tests for bounded parsing of the Android video stream protocol."""

from io import BytesIO

import pytest

from app.services.connectivity.penrose_mirror_protocol import (
    EncodedVideoPacket,
    MirrorProtocolError,
    ScrcpyVideoStreamReader,
    VideoSessionMetadata,
)


def u32(value):
    return value.to_bytes(4, "big")


def u64(value):
    return value.to_bytes(8, "big")


def session(width=1080, height=2400, resized=False):
    return u32(0x80000000 | int(resized)) + u32(width) + u32(height)


def packet(payload, *, pts=123456, config=False, key=False):
    flags = pts | ((1 << 62) if config else 0) | ((1 << 61) if key else 0)
    return u64(flags) + u32(len(payload)) + payload


def test_reads_h264_stream_header_and_keyframe():
    stream = BytesIO(b"h264" + session() + packet(b"encoded-frame", key=True))
    reader = ScrcpyVideoStreamReader(stream)
    header, metadata = reader.read_header()
    frame = reader.read_next()
    assert header.codec == "h264"
    assert header.mime_type == "video/avc"
    assert metadata == VideoSessionMetadata(1080, 2400, False)
    assert isinstance(frame, EncodedVideoPacket)
    assert frame.payload == b"encoded-frame"
    assert frame.presentation_time_us == 123456
    assert frame.key_frame is True
    assert frame.codec_config is False


def test_reads_codec_configuration_packet():
    stream = BytesIO(b"h265" + session(720, 1600) + packet(b"sps-pps", config=True))
    reader = ScrcpyVideoStreamReader(stream)
    reader.read_header()
    frame = reader.read_next()
    assert frame.codec_config is True
    assert frame.key_frame is False
    assert frame.payload == b"sps-pps"


def test_reads_dynamic_session_resize_metadata():
    stream = BytesIO(b"\x00av1" + session() + session(720, 1600, resized=True))
    reader = ScrcpyVideoStreamReader(stream)
    reader.read_header()
    update = reader.read_next()
    assert update == VideoSessionMetadata(720, 1600, True)


def test_rejects_unsupported_codec():
    reader = ScrcpyVideoStreamReader(BytesIO(b"mp4v" + session()))
    with pytest.raises(MirrorProtocolError, match="Unsupported video codec"):
        reader.read_header()


def test_rejects_oversized_packet_before_reading_payload():
    header = b"h264" + session() + u64(1) + u32(1024)
    reader = ScrcpyVideoStreamReader(BytesIO(header), max_packet_bytes=512)
    reader.read_header()
    with pytest.raises(MirrorProtocolError, match="exceeds"):
        reader.read_next()


def test_rejects_invalid_dimensions():
    reader = ScrcpyVideoStreamReader(BytesIO(b"h264" + session(0, 2400)))
    with pytest.raises(MirrorProtocolError, match="dimensions"):
        reader.read_header()


def test_rejects_truncated_frame_payload():
    stream = BytesIO(b"h264" + session() + u64(1) + u32(8) + b"abc")
    reader = ScrcpyVideoStreamReader(stream)
    reader.read_header()
    with pytest.raises(MirrorProtocolError, match="Unexpected end"):
        reader.read_next()


def test_requires_header_before_packets_and_prevents_double_header():
    reader = ScrcpyVideoStreamReader(BytesIO(b"h264" + session()))
    with pytest.raises(MirrorProtocolError, match="read_header"):
        reader.read_next()
    reader.read_header()
    with pytest.raises(MirrorProtocolError, match="already been read"):
        reader.read_header()
