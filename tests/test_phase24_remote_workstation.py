"""Automated coverage for the Phase 24 remote device workstation.

The suite is deliberately split by evidence type:

* **automated** -- pure protocol, mapping, typed-ADB and session tests that run
  everywhere (all tests in this module).
* **simulated ADB / emulator** -- the fake ADB transport and fake capture agent
  used here model the device side without a handset. They prove orchestration
  and argument typing, not pixels.
* **physical device** -- *not* automated and not claimed by this module. A real
  handset run is recorded separately in the Phase 24 document with the exact
  commands, screenshots, recordings and hashes that were actually produced.

The twenty required scenarios map to tests as follows:

 1. feature flag off blocks every device action ......... test_flag_off_blocks_every_action
 2. USB discovery + identity + state normalisation ..... test_discovery_usb_and_wireless_serials
 3. wireless pairing vs connected distinction .......... test_pairing_state_distinguishes_pairing_from_connected
 4. explicit consent required to open a session ........ test_consent_is_required_before_connect
 5. RBAC + session ownership + replay/rate limiting .... test_ownership_and_input_replay_are_enforced
 6. agent install/start with typed extras .............. test_start_installs_and_starts_agent_with_typed_extras
 7. hello validation keeps encoded and panel sizes ..... test_hello_validates_panel_independently_of_frame
 8. token binding across the stream .................... test_stream_token_binding_and_ticket_single_use
 9. portrait containment mapping ....................... test_mapping_portrait_containment
10. landscape / rotation panel swap .................... test_mapping_landscape_rotation
11. letterbox and stale-generation rejection ........... test_mapping_rejects_letterbox_and_stale_generation
12. zoom / cover mapping ............................... test_mapping_zoom_and_cover
13. tap / long press / swipe dispatch .................. test_pointer_input_is_mapped_and_dispatched
14. text is base64-typed, never shell text ............. test_text_input_is_base64_typed_and_rejects_unicode
15. keys, scroll, rotate, volume ....................... test_key_scroll_rotate_and_volume_input
16. safe power confirmation ............................ test_power_input_requires_confirmation
17. screenshot evidence contract ....................... test_screenshot_is_real_png_evidence
18. recording evidence contract ........................ test_recording_is_device_native_mp4_evidence
19. reconnect / keyframe recovery ...................... test_refresh_reattaches_after_disconnect
20. clean teardown ..................................... test_stop_cleans_up_every_device_resource

Additional tests cover the fallback preview limit, the HTTP API contract and
the feature-disabled API status.
"""

from __future__ import annotations

import base64
import json
import struct
import threading
import urllib.error
import urllib.request

import pytest

from app.api.server import build_server
from app.services.connectivity.validation import stable_device_id
from app.services.remote_workstation.adb import (
    ADBClient,
    ADBCommandError,
    CommandResult,
    png_size,
)
from app.services.remote_workstation.config import (
    RemoteFeatureDisabled,
    RemoteWorkstationConfig,
)
from app.services.remote_workstation.evidence import EvidenceStore
from app.services.remote_workstation.mapping import (
    FrameGeometry,
    MappingError,
    Viewport,
    content_rect,
    device_point,
    normalized_point,
    panel_dimensions,
)
from app.services.remote_workstation.protocol import (
    PROTOCOL,
    FrameReader,
    ProtocolError,
    encode_frame,
    parse_hello,
    token_digest,
    token_matches,
)
from app.services.remote_workstation.session import (
    InputRejected,
    RemoteWorkstationError,
    RemoteWorkstationService,
    SessionOwnershipError,
    SessionStateError,
)

SERIAL = "RZ8W408X4SH"
WIRELESS = "adb-RZ8W408X4SH-BJu9eu._adb-tls-connect._tcp"
DEVICE_REF = stable_device_id(SERIAL)
IDENTITY = {"actor": "tech-1", "role": "technician"}


# --------------------------------------------------------------------- fixtures
def make_png(width=540, height=1200):
    """Build a minimal value with a valid PNG signature and IHDR dimensions."""
    return (
        b"\x89PNG\r\n\x1a\n"
        + struct.pack(">I", 13)
        + b"IHDR"
        + struct.pack(">II", width, height)
        + b"\x08\x06\x00\x00\x00"
        + b"\x00" * 32
    )


def make_mp4():
    return b"\x00\x00\x00\x18ftypisom" + b"\x00" * 96


PNG = make_png()
MP4 = make_mp4()


class FakeProcess:
    def __init__(self):
        self.waited = False

    def wait(self, timeout=None):
        self.waited = True
        return 0


class FakeADB:
    """Simulated ADB transport.

    It records typed calls instead of contacting a device. It does not model
    pixels; it exists to prove the host sends bounded, typed argument arrays.
    """

    def __init__(self, *, serial=SERIAL, state="authorized", wireless=False,
                 installed=False):
        self.serial = serial
        self.state = state
        self.wireless = wireless
        self.installed = installed
        self.calls = []
        self.forward_port = 5037

    def resolve(self):
        return "adb"

    def devices(self):
        self.calls.append(("devices",))
        return [self._summary()]

    def identity(self, serial, summary=None):
        self.calls.append(("identity", serial))
        return {
            "serial_masked": "RZ8****X4SH",
            "state": self.state,
            "transport": "wifi_adb" if self.wireless else "usb_adb",
            "connection": "wireless" if self.wireless else "usb",
            "pairing": "paired_not_connected" if self.wireless else "not_applicable",
            "manufacturer": "samsung",
            "model": "SM-M135FU",
            "product": "m13",
            "android": "14",
            "sdk": "34",
            "abi": "armeabi-v7a",
            "battery": {"level": 33, "status": "discharging", "external_power": False},
            "panel": {"width": 1080, "height": 2408},
            "rotation": 0,
        }

    def pairing_state(self, serial):
        return "paired_not_connected" if self.wireless else "not_applicable"

    def package_installed(self, serial, package):
        self.calls.append(("package_installed", package))
        return self.installed

    def install(self, serial, apk_path):
        self.calls.append(("install", str(apk_path)))
        self.installed = True
        return "Success"

    def start_activity(self, serial, component, extras=()):
        self.calls.append(("start_activity", component, tuple(extras)))
        return "Starting: Intent"

    def rotation_settings(self, serial):
        self.calls.append(("rotation_settings",))
        return {"accelerometer_rotation": "1", "user_rotation": "0"}

    def restore_rotation_settings(self, serial, settings):
        self.calls.append(("restore_rotation_settings", dict(settings)))

    def forward(self, serial, remote_socket, local_port=0):
        self.calls.append(("forward", remote_socket))
        return self.forward_port

    def remove_forward(self, serial, local_port):
        self.calls.append(("remove_forward", local_port))

    def force_stop(self, serial, package):
        self.calls.append(("force_stop", package))

    def tap(self, serial, x, y):
        self.calls.append(("tap", x, y))

    def swipe(self, serial, x1, y1, x2, y2, duration_ms):
        self.calls.append(("swipe", x1, y1, x2, y2, duration_ms))

    def keyevent(self, serial, keycode):
        self.calls.append(("keyevent", keycode))

    def text(self, serial, value):
        self.calls.append(("text", value))

    def rotate(self, serial, rotation):
        self.calls.append(("rotate", rotation))

    def screenshot(self, serial, *, max_bytes=16 * 1024 * 1024):
        self.calls.append(("screenshot",))
        return PNG

    def start_screenrecord(self, serial, remote_path, *, size, bitrate,
                           time_limit):
        self.calls.append(("start_screenrecord", remote_path, size, bitrate,
                           time_limit))
        return FakeProcess()

    def stop_screenrecord(self, serial, remote_path):
        self.calls.append(("stop_screenrecord", remote_path))
        return True

    def pull(self, serial, remote_path, local_path):
        self.calls.append(("pull", remote_path))
        with open(local_path, "wb") as handle:
            handle.write(MP4)
        return local_path

    def remove_file(self, serial, remote_path):
        self.calls.append(("remove_file", remote_path))

    def _summary(self):
        from app.services.remote_workstation.adb import DeviceSummary

        return DeviceSummary(
            serial=self.serial,
            state=self.state,
            transport="wifi_adb" if self.wireless else "usb_adb",
            properties={"model": "SM-M135FU"},
            connection="wireless" if self.wireless else "usb",
            pairing="connected",
        )


class FakeStream:
    """Simulated capture agent stream with explicit, inspectable health."""

    def __init__(self, port, token, session_id, *, queue_size=8,
                 generation=0, width=540, height=1200, rotation=0):
        self.port = port
        self.token = token
        self.session_id = session_id
        self.queue_size = queue_size
        self.generation = generation
        self.width = width
        self.height = height
        self.rotation = rotation
        self.connected = False
        self.streaming = False
        self.opened = False
        self.closed = False
        self.keyframes = 0

    def open(self, timeout=None):
        self.opened = True
        self.connected = True
        self.streaming = True
        return {
            "protocol": PROTOCOL,
            "codec": "h264",
            "width": self.width,
            "height": self.height,
            "panel_width": 1080,
            "panel_height": 2408,
            "rotation": self.rotation,
            "density": 450,
            "agent_version": "0.1.0",
            "token_digest": token_digest(self.token),
            "session_id": self.session_id,
            "model": "SM-M135FU",
            "manufacturer": "samsung",
            "android": "14",
        }

    def close(self):
        self.closed = True
        self.connected = False
        self.streaming = False

    def request_keyframe(self):
        self.keyframes += 1

    def health(self):
        return {
            "connected": self.connected,
            "streaming": self.streaming and self.connected,
            "codec": "h264",
            "width": self.width,
            "height": self.height,
            "rotation": self.rotation,
            "generation": self.generation,
            "frames_received": 10,
            "keyframes": 1,
            "fps": 30.0,
            "bitrate_kbps": 4000.0,
            "dropped_frames": 0,
            "queue_depth": 0,
            "latency_ms": 42.0,
            "reconnects": 0,
            "last_error": "",
        }


class StreamFactory:
    def __init__(self):
        self.streams = []

    def __call__(self, port, token, session_id, **kwargs):
        stream = FakeStream(port, token, session_id, **kwargs)
        self.streams.append(stream)
        return stream


def make_config(tmp_path, *, enabled=True, **overrides):
    apk = tmp_path / "penrose-agent.apk"
    apk.write_bytes(b"PK\x03\x04penrose-agent")
    values = {
        "enabled": enabled,
        "apk_path": apk,
        "evidence_root": tmp_path / "evidence",
        "max_sessions": 1,
        "input_per_second": 5,
    }
    values.update(overrides)
    return RemoteWorkstationConfig(**values)


def make_service(tmp_path, *, adb=None, enabled=True, config=None):
    adb = adb or FakeADB()
    factory = StreamFactory()
    config = config or make_config(tmp_path, enabled=enabled)
    service = RemoteWorkstationService(
        tmp_path / "phase24.sqlite3",
        config=config,
        adb=adb,
        stream_factory=factory,
        evidence=EvidenceStore(config.evidence_dir),
    )
    return service, adb, factory


def open_streaming_session(service, adb=None):
    adb = adb or service.adb
    connected = service.connect(IDENTITY, stable_device_id(adb.serial), consent=True)
    started = service.start(IDENTITY, connected["session_id"])
    assert started["state"] == "streaming"
    return started


# -------------------------------------------------------------- QR lifecycle
def test_qr_session_waits_for_handset_handshake_and_counts_as_active(tmp_path):
    service, _adb, _factory = make_service(tmp_path)
    created = service.create_qr_session(IDENTITY, consent=True)
    assert created["state"] == "awaiting_device"
    assert created["device"]["model"] == "Waiting for Android device"
    assert service.status(IDENTITY)["active_sessions"] == 1


# ----------------------------------------------------------------- scenario 1
def test_flag_off_blocks_every_action(tmp_path):
    service, _adb, _factory = make_service(tmp_path, enabled=False)
    status = service.status()
    assert status["enabled"] is False
    assert status["agent_apk_present"] is True

    with pytest.raises(RemoteFeatureDisabled):
        service.devices()
    with pytest.raises(RemoteFeatureDisabled):
        service.connect(IDENTITY, DEVICE_REF, consent=True)


# ------------------------------------------------------------- scenarios 2 + 3
class Runner:
    def __init__(self, output):
        self.output = output
        self.argvs = []

    def __call__(self, argv, timeout, binary):
        self.argvs.append(list(argv))
        return CommandResult(argv=list(argv), returncode=0, stdout=self.output)


def test_discovery_usb_and_wireless_serials():
    output = (
        "List of devices attached\n"
        f"{SERIAL}            device usb:1-1 product:m13 model:SM_M135FU "
        "device:m13 transport_id:3\n"
        f"{WIRELESS} device product:m13 model:SM_M135FU transport_id:5\n"
        "OFFLINE123             offline transport_id:6\n"
    ).encode()
    runner = Runner(output)
    client = ADBClient(executable="adb", runner=runner)
    devices = client.devices()
    by_serial = {item.serial: item for item in devices}
    assert by_serial[SERIAL].state == "authorized"
    assert by_serial[SERIAL].transport == "usb_adb"
    assert by_serial[WIRELESS].state == "authorized"
    assert by_serial[WIRELESS].transport == "wifi_adb"
    assert by_serial["OFFLINE123"].state == "offline"
    assert runner.argvs[0][1:] == ["devices", "-l"]


def test_pairing_state_distinguishes_pairing_from_connected():
    pairing_output = (
        b"List of discovered mdns services\n"
        b"adb-RZ8W408X4SH-BJu9eu\t_adb-tls-pairing._tcp\t192.168.1.5:37000\n"
    )
    client = ADBClient(executable="adb", runner=Runner(pairing_output))
    assert client.pairing_state(WIRELESS) == "paired_not_connected"

    connected_output = (
        b"List of discovered mdns services\n"
        b"adb-RZ8W408X4SH-BJu9eu\t_adb-tls-connect._tcp\t192.168.1.5:37123\n"
    )
    client = ADBClient(executable="adb", runner=Runner(connected_output))
    assert client.pairing_state(WIRELESS) == "connected"


# ----------------------------------------------------------------- scenario 4
def test_consent_is_required_before_connect(tmp_path):
    service, adb, _factory = make_service(tmp_path)
    with pytest.raises(RemoteWorkstationError):
        service.connect(IDENTITY, DEVICE_REF, consent=False)
    assert not any(call[0] in {"forward", "install"} for call in adb.calls)
    assert service.status()["active_sessions"] == 0


# ----------------------------------------------------------------- scenario 5
def test_ownership_and_input_replay_are_enforced(tmp_path):
    service, _adb, _factory = make_service(tmp_path, config=make_config(
        tmp_path, input_per_second=2
    ))
    session = open_streaming_session(service)
    sid = session["session_id"]

    other = {"actor": "tech-2", "role": "technician"}
    with pytest.raises(SessionOwnershipError):
        service.input(other, sid, {"kind": "key", "key": "home", "seq": 1})

    first = {"kind": "key", "key": "home", "seq": 1}
    assert service.input(IDENTITY, sid, first)["accepted"] is True
    with pytest.raises(InputRejected):
        service.input(IDENTITY, sid, first)  # replay of the same seq

    assert service.input(IDENTITY, sid, {"kind": "key", "key": "back", "seq": 2})
    with pytest.raises(InputRejected):
        service.input(IDENTITY, sid, {"kind": "key", "key": "home", "seq": 3})


# ----------------------------------------------------------------- scenario 6
def test_start_installs_and_starts_agent_with_typed_extras(tmp_path):
    service, adb, _factory = make_service(tmp_path)
    connected = service.connect(IDENTITY, DEVICE_REF, consent=True)
    assert connected["session_token"]
    started = service.start(IDENTITY, connected["session_id"])
    assert started["state"] == "streaming"

    install = [call for call in adb.calls if call[0] == "install"]
    assert install and install[0][1].endswith("penrose-agent.apk")
    activity = [call for call in adb.calls if call[0] == "start_activity"][-1]
    component, extras = activity[1], activity[2]
    assert component == "lab.penrose.remoteagent/.MainActivity"
    flags = {item[0] for item in extras}
    assert flags <= {"--es", "--ei", "--ez"}
    keys = {item[1] for item in extras}
    assert {"penrose_session_token", "penrose_session_id", "penrose_bitrate",
            "penrose_fps"} <= keys


# ----------------------------------------------------------------- scenario 7
def test_hello_validates_panel_independently_of_frame():
    hello = parse_hello(json.dumps({
        "protocol": PROTOCOL,
        "codec": "h264",
        "width": 540,
        "height": 1200,
        "panel_width": 1080,
        "panel_height": 2408,
        "rotation": 1,
        "density": 450,
        "token_digest": token_digest("secret"),
    }).encode())
    assert hello["width"] == 540 and hello["height"] == 1200
    assert hello["panel_width"] == 1080 and hello["panel_height"] == 2408
    assert hello["rotation"] == 1
    assert token_matches("secret", hello["token_digest"])
    assert not token_matches("other", hello["token_digest"])

    with pytest.raises(ProtocolError):
        parse_hello(json.dumps({
            "protocol": "other/1", "codec": "h264", "width": 10, "height": 10,
        }).encode())
    with pytest.raises(ProtocolError):
        parse_hello(json.dumps({
            "protocol": PROTOCOL, "codec": "vp9", "width": 10, "height": 10,
        }).encode())


# ----------------------------------------------------------------- scenario 8
def test_stream_token_binding_and_ticket_single_use(tmp_path):
    service, _adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]

    with pytest.raises(SessionOwnershipError):
        service.live_stream(IDENTITY, sid, "wrong-token")

    issued = service.issue_stream_ticket(IDENTITY, sid)
    redeemed_session, stream = service.redeem_stream_ticket(issued["ticket"])
    assert redeemed_session.session_id == sid and stream.health()["streaming"]
    with pytest.raises(SessionOwnershipError):
        service.redeem_stream_ticket(issued["ticket"])  # single use


# ----------------------------------------------------------- scenarios 9 - 12
def test_mapping_portrait_containment():
    viewport = Viewport(540, 1200)
    frame = FrameGeometry(540, 1200, 1080, 2400)
    rect = content_rect(viewport, frame)
    assert (rect.left, rect.top, rect.width, rect.height) == (0, 0, 540, 1200)
    assert device_point(270, 600, viewport, frame) == (540, 1200)
    assert normalized_point(0.5, 0.5, frame, stream_generation=1,
                            current_generation=1) == (540, 1200)
    assert normalized_point(1, 1, frame, stream_generation=1,
                            current_generation=1) == (1079, 2399)


def test_mapping_landscape_rotation():
    assert panel_dimensions(1080, 2400, 1) == (2400, 1080)
    assert panel_dimensions(1080, 2400, 3) == (2400, 1080)
    assert panel_dimensions(1080, 2400, 0) == (1080, 2400)

    viewport = Viewport(1200, 540)
    frame = FrameGeometry(1200, 540, 2400, 1080, rotation=1)
    rect = content_rect(viewport, frame)
    assert rect.width == 1200 and rect.height == 540
    assert device_point(1200, 540, viewport, frame) == (2399, 1079)


def test_mapping_rejects_letterbox_and_stale_generation():
    viewport = Viewport(600, 1200)
    frame = FrameGeometry(540, 1200, 1080, 2400)
    rect = content_rect(viewport, frame)
    assert rect.left == 30
    with pytest.raises(MappingError):
        device_point(10, 600, viewport, frame)  # letterbox
    with pytest.raises(MappingError):
        device_point(300, 1300, viewport, frame)  # outside frame
    with pytest.raises(MappingError):
        normalized_point(0.5, 0.5, frame, stream_generation=1,
                         current_generation=2)  # stale
    with pytest.raises(MappingError):
        normalized_point(1.2, 0.5, frame, stream_generation=1,
                         current_generation=1)


def test_mapping_zoom_and_cover():
    viewport = Viewport(540, 1200, zoom=2)
    frame = FrameGeometry(540, 1200, 1080, 2400)
    rect = content_rect(viewport, frame)
    assert rect.width == 1080 and rect.left == -270
    assert device_point(270, 600, viewport, frame) == (540, 1200)

    cover = content_rect(Viewport(600, 1200), frame, fit="cover")
    assert cover.width == 600 and cover.height > 1200
    with pytest.raises(MappingError):
        content_rect(viewport, frame, fit="stretch")


# ----------------------------------------------------------- scenarios 13 - 16
def test_pointer_input_is_mapped_and_dispatched(tmp_path):
    service, adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]

    tap = service.input(IDENTITY, sid, {
        "kind": "tap", "x": 0.5, "y": 0.5, "seq": 1, "generation": 0,
    })
    assert tap["accepted"] and ("tap", 540, 1204) in adb.calls

    longpress = service.input(IDENTITY, sid, {
        "kind": "longpress", "x": 0.25, "y": 0.25, "duration_ms": 900,
        "seq": 2, "generation": 0,
    })
    assert longpress["accepted"]
    assert adb.calls[-1][0] == "swipe" and adb.calls[-1][5] == 900

    swipe = service.input(IDENTITY, sid, {
        "kind": "swipe", "x": 0.2, "y": 0.8, "to_x": 0.8, "to_y": 0.2,
        "duration_ms": 250, "seq": 3, "generation": 0,
    })
    assert swipe["accepted"] and adb.calls[-1][0] == "swipe"

    with pytest.raises(InputRejected):
        service.input(IDENTITY, sid, {
            "kind": "tap", "x": 0.5, "y": 0.5, "seq": 4, "generation": 99,
        })


def test_text_input_is_base64_typed_and_rejects_unicode():
    runner = Runner(b"")
    client = ADBClient(executable="adb", runner=runner)
    client.text(SERIAL, "hello; reboot")
    argv = runner.argvs[-1]
    assert argv[1:] == ["-s", SERIAL, "shell", "input", "text", argv[-1]]
    expression = argv[-1]
    assert expression.startswith('"$(echo ') and expression.endswith(' | base64 -d)"')
    encoded = expression.split()[1]
    assert base64.b64decode(encoded) == b"hello; reboot"
    assert "reboot" not in expression

    with pytest.raises(ADBCommandError):
        client.text(SERIAL, "café")


def test_key_scroll_rotate_and_volume_input(tmp_path):
    service, adb, _factory = make_service(
        tmp_path, config=make_config(tmp_path, input_per_second=20)
    )
    session = open_streaming_session(service)
    sid = session["session_id"]

    for seq, key in enumerate(["back", "home", "recent", "volume_up",
                               "volume_down", "enter"], start=1):
        service.input(IDENTITY, sid, {"kind": "key", "key": key, "seq": seq})
    keyevents = [call[1] for call in adb.calls if call[0] == "keyevent"]
    assert keyevents == [
        "KEYCODE_BACK", "KEYCODE_HOME", "KEYCODE_APP_SWITCH",
        "KEYCODE_VOLUME_UP", "KEYCODE_VOLUME_DOWN", "KEYCODE_ENTER",
    ]

    service.input(IDENTITY, sid, {"kind": "scroll", "direction": "down", "seq": 7})
    assert adb.calls[-1][0] == "swipe"

    rotated = service.input(IDENTITY, sid, {
        "kind": "rotate", "rotation": 1, "seq": 8,
    })
    assert rotated["detail"] == "rotation 1"
    assert ("rotate", 1) in adb.calls
    assert _factory.streams[0].keyframes >= 1

    with pytest.raises(InputRejected):
        service.input(IDENTITY, sid, {"kind": "key", "key": "launch_missiles",
                                      "seq": 9})


def test_power_input_requires_confirmation(tmp_path):
    service, adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]
    with pytest.raises(InputRejected):
        service.input(IDENTITY, sid, {"kind": "power", "seq": 1})
    assert ("keyevent", "KEYCODE_POWER") not in adb.calls
    accepted = service.input(IDENTITY, sid, {
        "kind": "power", "confirm": True, "seq": 2,
    })
    assert accepted["accepted"]
    assert ("keyevent", "KEYCODE_POWER") in adb.calls


# ----------------------------------------------------------- scenarios 17 + 18
def test_screenshot_is_real_png_evidence(tmp_path):
    service, _adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]
    record = service.screenshot(IDENTITY, sid, case_reference="R-2026-0142")
    assert record["kind"] == "screenshot"
    assert record["media_type"] == "image/png"
    assert record["case_reference"] == "R-2026-0142"
    assert record["size_bytes"] == len(PNG)
    assert record["capture_method"] == "adb exec-out screencap -p"
    assert record["stream_active"] is True
    assert record["evidence_contract"]["diagnostic_status"] == "not_a_hardware_diagnosis"

    path, _stored = service.evidence_file(IDENTITY, record["evidence_id"])
    assert path.read_bytes() == PNG
    assert png_size(path.read_bytes()) == (540, 1200)
    sidecar = path.with_suffix(".json")
    assert json.loads(sidecar.read_text(encoding="utf-8"))["sha256"] == record["sha256"]

    listed = service.evidence(IDENTITY)["evidence"]
    assert any(item["evidence_id"] == record["evidence_id"] for item in listed)

    with pytest.raises(ValueError):
        service.screenshot(IDENTITY, sid, case_reference="../escape")


def test_recording_is_device_native_mp4_evidence(tmp_path):
    service, adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]

    start = service.record_start(IDENTITY, sid)
    assert start["recording"] is True
    assert start["source"] == "adb shell screenrecord"
    with pytest.raises(SessionStateError):
        service.record_start(IDENTITY, sid)  # already running

    record = service.record_stop(IDENTITY, sid)
    assert record["kind"] == "recording"
    assert record["media_type"] == "video/mp4"
    assert record["capture_method"].startswith("adb shell screenrecord")
    assert record["recording"]["stopped_cleanly"] is True
    path, _stored = service.evidence_file(IDENTITY, record["evidence_id"])
    assert path.read_bytes()[:8] == MP4[:8]
    assert any(call[0] == "remove_file" for call in adb.calls)


# ----------------------------------------------------------- scenarios 19 + 20
def test_refresh_reattaches_after_disconnect(tmp_path):
    service, _adb, factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]

    factory.streams[0].connected = False
    factory.streams[0].streaming = False
    refreshed = service.refresh(IDENTITY, sid)
    assert refreshed["state"] == "streaming"
    assert refreshed["reconnects"] == 1
    assert len(factory.streams) == 2
    assert refreshed["stream"]["connected"] is True


def test_stop_cleans_up_every_device_resource(tmp_path):
    service, adb, factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]

    stopped = service.stop(IDENTITY, sid, reason="technician_stopped")
    assert stopped["state"] == "stopped"
    assert stopped["end_reason"] == "technician_stopped"
    assert factory.streams[0].closed is True
    assert any(call[0] == "remove_forward" for call in adb.calls)
    assert ("force_stop", "lab.penrose.remoteagent") in adb.calls
    assert any(call[0] == "restore_rotation_settings" for call in adb.calls)
    with pytest.raises(RemoteWorkstationError):
        service.refresh(IDENTITY, sid)


# ------------------------------------------------------------- extra behaviours
def test_fallback_preview_is_rate_limited_and_not_evidence(tmp_path):
    service, _adb, _factory = make_service(tmp_path)
    session = open_streaming_session(service)
    sid = session["session_id"]
    token = session.get("session_token") or service._sessions[sid].token

    first = service.live_snapshot(IDENTITY, sid, session_token=token)
    assert first["saved_as_evidence"] is False
    assert base64.b64decode(first["data"]).startswith(b"\x89PNG")
    assert (first["width"], first["height"]) == (540, 1200)

    with pytest.raises(SessionOwnershipError):
        service.live_snapshot(IDENTITY, sid, session_token="wrong")

    service.live_snapshot(IDENTITY, sid, session_token=token)
    with pytest.raises(InputRejected):
        service.live_snapshot(IDENTITY, sid, session_token=token)
    assert service.evidence(IDENTITY)["count"] == 0


def test_protocol_framing_round_trip_and_limits():
    payload = b"keyframe-bytes"
    wire = encode_frame(3, payload, flags=1, pts_us=123456)
    reader = FrameReader()
    reader.feed(wire[:7])
    assert reader.next_frame() is None
    reader.feed(wire[7:])
    kind, flags, pts, value = reader.next_frame()
    assert (kind, flags, pts, value) == (3, 1, 123456, payload)

    with pytest.raises(ProtocolError):
        encode_frame(3, b"x" * (16 * 1024 * 1024 + 1))

    corrupt = FrameReader()
    corrupt.feed(b"NOPE" + b"\x00" * 20)
    with pytest.raises(ProtocolError):
        corrupt.next_frame()


def test_typed_adb_arguments_reject_shell_interpretation():
    runner = Runner(b"")
    client = ADBClient(executable="adb", runner=runner)
    client.tap(SERIAL, 12, 34)
    assert runner.argvs[-1][1:] == ["-s", SERIAL, "shell", "input", "tap", "12", "34"]
    client.swipe(SERIAL, 1, 2, 3, 4, 500)
    assert runner.argvs[-1][1:] == [
        "-s", SERIAL, "shell", "input", "swipe", "1", "2", "3", "4", "500",
    ]
    client.start_activity(SERIAL, "pkg/.Main", extras=(("--es", "k", "v"),))
    assert runner.argvs[-1][1:] == [
        "-s", SERIAL, "shell", "am", "start", "-W", "-n", "pkg/.Main",
        "--es", "k", "v",
    ]
    with pytest.raises(ADBCommandError):
        client.start_activity(SERIAL, "pkg/.Main",
                              extras=(("--eval", "k", "v"),))


# --------------------------------------------------------------------- API
class ApiServer:
    def __init__(self, tmp_path, service):
        self.server = build_server(
            "127.0.0.1", 0, tmp_path / "api.sqlite3", remote=service
        )
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"

    def request(self, method, path, body=None, raw=False):
        data = None if body is None else json.dumps(body).encode()
        request = urllib.request.Request(
            self.base + path,
            data=data,
            method=method,
            headers={"Content-Type": "application/json"},
        )
        try:
            with urllib.request.urlopen(request, timeout=15) as response:
                payload = response.read()
                if raw:
                    return response.status, dict(response.headers), payload
                return response.status, json.loads(payload)
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def close(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)


@pytest.fixture
def api(tmp_path):
    service, _adb, _factory = make_service(tmp_path)
    instance = ApiServer(tmp_path, service)
    yield instance
    instance.close()


def test_api_contract_for_a_live_session(api):
    status, payload = api.request("GET", "/api/remote/status")
    assert status == 200 and payload["enabled"] is True

    status, payload = api.request("GET", "/api/remote/devices")
    assert status == 200 and payload["devices"][0]["model"] == "SM-M135FU"

    status, payload = api.request("POST", "/api/remote/sessions", {
        "device_ref": DEVICE_REF, "consent": True,
        "case_reference": "R-2026-0142",
    })
    assert status == 201 and payload["state"] == "connected"
    sid = payload["session_id"]
    assert payload["session_token"]

    status, payload = api.request("POST", f"/api/remote/sessions/{sid}/start", {})
    assert status == 200 and payload["state"] == "streaming"

    status, payload = api.request("POST", f"/api/remote/sessions/{sid}/input", {
        "command": {"kind": "key", "key": "home", "seq": 1},
    })
    assert status == 200 and payload["accepted"] is True

    status, payload = api.request("POST", f"/api/remote/sessions/{sid}/screenshot", {})
    assert status == 200 and payload["kind"] == "screenshot"
    evidence_id = payload["evidence_id"]

    status, payload = api.request("GET", "/api/remote/evidence")
    assert status == 200 and payload["count"] == 1

    status, headers, body = api.request(
        "GET", f"/api/remote/evidence/{evidence_id}/file", raw=True
    )
    assert status == 200 and headers["Content-Type"] == "image/png"
    assert body == PNG

    status, payload = api.request(
        "POST", f"/api/remote/sessions/{sid}/stream-ticket", {}
    )
    assert status == 200 and payload["single_use"] is True

    status, payload = api.request("GET", "/api/remote/nope")
    assert status == 404


def test_api_feature_flag_off_returns_conflict(tmp_path):
    service, _adb, _factory = make_service(tmp_path, enabled=False)
    instance = ApiServer(tmp_path, service)
    try:
        status, payload = instance.request("GET", "/api/remote/status")
        assert status == 200 and payload["enabled"] is False
        status, payload = instance.request("GET", "/api/remote/devices")
        assert status == 409
        assert "disabled" in payload["error"]
    finally:
        instance.close()


def test_remote_workstation_page_is_served(api):
    status, _headers, body = api.request(
        "GET", "/remote-workstation", raw=True
    )
    assert status == 200
    assert b"Remote device workstation" in body
    assert b"WebCodecs" in body or b"VideoDecoder" in body
