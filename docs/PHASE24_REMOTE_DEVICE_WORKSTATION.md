# Phase 24 — Remote device workstation

A Penrose-owned remote workstation for a physically connected Android handset:
native screen mirroring, an interactive handset mock-up, remote input, and
genuine screenshot/recording evidence attached to a repair case.

This document is the implementation record, the operator guide and the licence
inventory. It states plainly what is automated, what is simulated and what has
been verified on a physical device.

- **Branch:** `phase24-remote-device-workstation` (based on `origin/main`
  `83e3e8e`, "Link USB discovery evidence to dead-phone assessment").
- **Merge status:** merged to `main` on 2026-12-10 with maintainer
  authorisation. Physical-device verification remains pending (§9.4).
- **Feature flag:** `PENROSE_PHASE24_REMOTE_WORKSTATION` (off by default).

> **Evidence discipline.** Nothing in this phase fabricates a device, a frame
> or a result. A mirror only exists after the capture agent actually connects,
> and every screenshot/recording is a genuine device artefact with a SHA-256
> digest. Physical-device claims are only made in
> [§9 Physical verification](#9-physical-verification) where the exact run is
> recorded.

---

## 1. Pre-flight audit (performed before coding)

This audit was completed before any Phase 24 code was written, as required.

### 1.1 Repository and branch state

| Item | Observation at audit time |
| --- | --- |
| Local clone | `penrose-mobile-service-lab` at `83e3e8e` = `origin/main` |
| Working branch | `phase24-remote-device-workstation`, 0 commits ahead of `main` before Phase 24 |
| Uncommitted work before Phase 24 | untracked `data/` (local SQLite workspace); left untouched |
| Phase 23 / PR #48 | open, **not merged**, `mergeable_state: clean`, head `feature/phase23-instrument-evidence-framework` @ `5c93f999…` |
| Migration head | `008_device_history (head)` at Phase 24 time; Phase 26 added `009_email_registrations` |
| Test baseline | `353 passed, 1 skipped, 1 pre-existing environmental failure` |
| CI | `ruff check .`, `compileall`, migration-head assertion, `pytest`, wheel build, Windows connectivity job |

The one baseline failure is
`tests/test_phase12_dashboard.py::test_dashboard_api_enforces_authentication_and_validates_periods`,
which asserts `device.connected is False`. It fails **because a real handset is
connected** to the workstation, so it is environmental, not a code regression.
It is unchanged by this phase.

### 1.2 Existing modules reviewed

- `app/services/connectivity/` — USB/mDNS discovery, state normalisation,
  serial validation, redaction.
- `app/engines/android_diagnostics/` — read-only diagnostics, `SafeCommandRunner`,
  `is_valid_serial`.
- `app/services/diagnostics/`, `app/services/repair/` — evidence and case model.
- `app/api/server.py` — handler/service wiring, identity/RBAC, WebSocket upgrade.
- `app/api/static/` — existing dashboard/report UI patterns.
- Alembic `008_device_history` — evidence/session persistence conventions.

### 1.3 Prior mirroring attempts and why they were rejected

| Branch | Finding | Decision |
| --- | --- | --- |
| `feature/penrose-native-mirroring-engine` | vendors scrcpy v5.0.1 under `third_party/scrcpy` and ships the external app | rejected — violates "Penrose must own the engine; do not copy an external app and rename it" |
| `feature/usb-wireless-screen-mirroring` | 443-line stub; no working capture pipeline | rejected — not a real implementation |

### 1.4 Numbering conflict (flagged)

Remote branches `feature/phase24-thermal-image-evidence` and
`feature/phase25-thermal-case-storage-viewer` already exist, so "Phase 24" is
overloaded. This branch is the **remote device workstation** phase and does not
touch the thermal-evidence work. The maintainer should resolve numbering before
merge; this document uses "Phase 24 = remote device workstation".

### 1.5 Proposed file map (as built)

```
android/penrose-agent/                     Penrose-owned capture agent (Java)
  AndroidManifest.xml
  README.md
  src/lab/penrose/remoteagent/
    Protocol.java        PNR1 framing, hello, control parsing
    EncoderPipeline.java MediaProjection + MediaCodec H.264 Annex-B
    AgentServer.java     LocalServerSocket + handshake + video pump
    CaptureService.java  foreground service (type mediaProjection)
    MainActivity.java    MediaProjection consent + service start / QR redeem
    TlsPin.java          pinned TLS client for the QR LAN stream
  build/penrose-agent.apk                  built, signed artefact
scripts/build_android_agent.ps1            reproducible SDK-only build
app/services/remote_workstation/
  config.py  protocol.py  mapping.py  adb.py  stream.py  evidence.py  session.py
app/api/static/remote_workstation.html      three-panel UI
app/api/server.py                          /api/remote/* + WS + evidence file
tests/test_phase24_remote_workstation.py   26 automated tests
docs/PHASE24_REMOTE_DEVICE_WORKSTATION.md  this document
```

### 1.6 Risks identified

| Risk | Mitigation |
| --- | --- |
| MediaProjection consent cannot be granted non-interactively | explicit on-handset dialog; session stays `awaiting_consent` until approved; no silent capture |
| `adb` is an external tool | typed argument arrays only, bounded/validated values, no shell interpolation; licence documented |
| Secure windows render black | documented limitation; never claimed as a fault or bypassed |
| Wireless ADB pairing vs connected confusion | explicit `pairing` and `connection` fields; pairing status read from mDNS |
| Rotation changes frame geometry | host reads rotation from hello; keyframe requested on rotation |
| Text injection via shell | ASCII base64 + `base64 -d`; non-ASCII rejected |
| Phase 23 not merged | Phase 24 branches from `main`; no dependency on PR #48 files |

### 1.7 Architecture decision record (ADR-24)

**Decision.** Build a small Penrose-owned Android capture agent (Java, platform
MediaProjection + MediaCodec) that streams Annex-B H.264 over a
`LocalServerSocket` reached through `adb forward`, with a minimal `PNR1` framing
protocol, and send all input separately as typed `adb shell input` argument
vectors from the host.

**Alternatives considered.**

1. Vendor/wrap scrcpy — rejected: does not satisfy "Penrose owns the engine".
2. `adb shell screenrecord` as the live stream — rejected: not interactive, not
   low-latency, explicitly disallowed for live mirroring.
3. A full Android app framework (Gradle/Compose) — rejected: heavyweight for a
   single capture service; SDK-only build keeps the dependency surface minimal.
4. Cloud relay / public ADB — rejected: out of scope and unsafe.

**Consequences.**

- The agent is capture-only; input requires the host's typed ADB dispatcher.
- The wire protocol is tiny and auditable; no credentials or serials on the wire.
- Builds need only the installed Android SDK + JDK (no Gradle, no third-party
  libraries).
- MediaProjection consent is always visible and per-launch.

---

## 2. Architecture

```
┌──────────────────────────── Browser (Penrose UI) ───────────────────────────┐
│ remote_workstation.html                                                     │
│  • device list / consent / start / stop                                      │
│  • <canvas> handset mock-up                                                  │
│  • WebCodecs VideoDecoder (avc, annexb)  ── fallback: snapshot preview       │
│  • pointer/keyboard → normalised input → POST /api/remote/sessions/{id}/input │
└───────────────▲───────────────────────────────┬─────────────────────────────┘
                │ WebSocket (stream ticket)      │ JSON commands
┌───────────────┴───────────────────────────────▼─────────────────────────────┐
│ Penrose host (Python, app/services/remote_workstation)                       │
│  session.py   consent, RBAC, ownership, audit, input, evidence, teardown     │
│  stream.py    MirrorStream: handshake, bounded queue, metrics, control       │
│  adb.py       typed argv ADB client (devices, forward, install, input, …)    │
│  mapping.py   contain/cover + zoom/pan + rotation + stale-generation checks  │
│  evidence.py  PNG/MP4 sidecars, SHA-256, case reference, contract            │
└───────────────▲───────────────────────────────┬─────────────────────────────┘
                │ adb forward tcp:PORT → localabstract:penrose24_capture
┌───────────────┴───────────────────────────────▼─────────────────────────────┐
│ Penrose capture agent (Android, lab.penrose.remoteagent)                     │
│  MainActivity → MediaProjection consent → CaptureService (foreground)        │
│  AgentServer  → hello + video/stats frames over LocalServerSocket            │
│  EncoderPipeline → MediaCodec H.264 Annex-B, adaptive bitrate/fps            │
└──────────────────────────────────────────────────────────────────────────────┘
```

### 2.1 Host components

| File | Responsibility |
| --- | --- |
| `config.py` | Feature flag, bounded limits, env-var loading, APK resolution |
| `protocol.py` | `PNR1` frame encode/decode, hello validation, control messages, token digests |
| `mapping.py` | Pure coordinate math: contain/cover, zoom, pan, rotation, stale-generation rejection |
| `adb.py` | Typed ADB client: discovery, pairing, identity, battery, rotation, forward, install/start/stop, tap/swipe/key/text/rotate, screenshot, recording, pull |
| `stream.py` | `MirrorStream`: TCP or TLS socket, hello/token check, bounded frame queue, stats, clock sync, keyframe control |
| `lan.py` | QR LAN listener: TLS 1.2+ with a short-lived self-signed certificate per enrollment and SHA-256 fingerprint |
| `enrollment.py` | Short-lived single-use QR attempts; binds the stream token and TLS certificate fingerprint to the session |
| `evidence.py` | Evidence store: file + JSON sidecar, SHA-256, media type, case reference, contract, limitations |
| `session.py` | `RemoteWorkstationService`: consent, RBAC/ownership, audit, input validation/rate/replay, screenshots/recording, stream tickets, snapshot fallback, teardown |

### 2.2 Agent components

| File | Responsibility |
| --- | --- |
| `MainActivity.java` | Launches MediaProjection consent, starts `CaptureService` |
| `CaptureService.java` | Visible foreground service of type `mediaProjection`; opens the local abstract socket |
| `AgentServer.java` | Accepts one host connection, sends hello, pumps video/stats, honours control |
| `EncoderPipeline.java` | MediaProjection → MediaCodec H.264 Annex-B; restarts on rotation/display change; bitrate/fps/keyframe |
| `Protocol.java` | Mirrors `PNR1` framing and hello fields |
| `DeviceProfile.java` | Bounded hardware identity fields from public Android APIs, added to hello |
| `TlsPin.java` | TLS client with SHA-256 certificate pinning for the QR LAN stream |

### 2.3 Session lifecycle

```
connected ──start──▶ starting ──agent hello──▶ streaming
   │                    │                         │
   │                    └──agent missing/denied──▶ interrupted ──refresh──▶ streaming
   └──stop/abort/disconnect──────────────────────────────────────────────────▶ stopped/aborted
```

Teardown always removes the `adb forward`, force-stops the agent, restores the
rotation settings it changed, stops any recording, and clears the stream. A
session that never reaches `streaming` never produced evidence, because evidence
is only written from real device bytes.

---

## 3. Wire protocol (`penrose-mirror/1`)

Every frame is an 18-byte big-endian header followed by a bounded payload:

| Field | Type | Meaning |
| --- | --- | --- |
| magic | 4 bytes | `PNR1` |
| type | u8 | `1` hello, `2` config, `3` video, `4` stats, `5` bye, `0x10` control |
| flags | u8 | bit 0 = key frame, bit 1 = codec config |
| pts | u64 | device presentation timestamp (µs) |
| length | u32 | payload length |

Limits: payload ≤ 16 MiB, metadata ≤ 64 KiB, buffer ≤ 48 MiB. A truncated or
oversized frame is rejected **before** its buffer is allocated.

**Hello** (JSON, type 1) carries:

```json
{
  "protocol": "penrose-mirror/1",
  "codec": "h264",
  "width": 540, "height": 1200,
  "panel_width": 1080, "panel_height": 2408,
  "rotation": 0, "density": 450,
  "agent_version": "1.0",
  "token_digest": "<sha256 of session token>",
  "session_id": "<host session id>"
}
```

`width`/`height` are the **encoded** stream size; `panel_width`/`panel_height`
are the **physical** panel. The host maps normalised coordinates to the physical
panel, so a downscaled or rotated stream still taps the right pixels.

The protocol never carries credentials, pairing codes or device serials. The
stream is bound to the session by the SHA-256 token digest, compared in constant
time.

**Control** (type `0x10`, host→agent): `sync`, `set_bitrate`, `set_frame_rate`,
`request_keyframe`, `stop`, `ping`. **Stats** (type 4) reports frames, keyframes,
fps, bitrate, dropped frames, queue depth and latency for the metrics panel.

---

## 3A. QR LAN connection workflow

The workstation can enroll a handset without USB or ADB pairing. The phone
camera (or any QR scanner) opens a `penrose://enroll?...` deep link, the agent
redeems a single-use token, and the agent connects back to a LAN listener on
the workstation.

Steps:

1. Open `http://<workstation-lan-ip>:<port>/remote-workstation` (or set
   `PENROSE_WORKSTATION_URL=http://<lan-ip>:<port>`). Loopback URLs are refused
   for QR because the phone cannot reach them.
2. Tick the authorisation box and press **Connect with QR**.
3. The workstation creates a pending session (`awaiting_device`), opens a LAN
   listener on a random port and shows a QR code valid for 180 seconds.
4. The agent redeems `POST /api/remote/enrollment/redeem` with the attempt id,
   session id and token. Redemption is single use, session bound and time
   limited. The attempt moves to `redeemed` and the session stays
   `awaiting_device` - it is **not** connected yet.
5. The agent asks for MediaProjection consent on the handset, then connects to
   the listener over TLS. The QR code carries `tls_fingerprint`, the SHA-256
   fingerprint of the short-lived self-signed certificate for this enrollment;
   the agent refuses any certificate that does not match that pin. After the
   TLS handshake it sends the `penrose-mirror/1` hello with the SHA-256 digest
   of the session token, the session id and its device identity.
6. Only after the TLS pin, token digest and session id match does the session
   become `streaming`, the attempt become `connected` and the device identity
   appear in the workstation and Hardware Intelligence panel.

Security and robustness:

* Tokens are 32 random bytes from `secrets.token_urlsafe(32)`; the enrollment
  manager keeps only the SHA-256 digest. Secrets are never written to audit
  details.
* A wrong-token, silent or broken stray connection closes only that socket. The
  listener keeps waiting for the real handset until a valid handshake, cancel,
  session stop or the 180-second deadline.
* Creating a new QR for the same session supersedes older attempts.
* Stop and cancel close the listener, mark unused attempts `cancelled` and make
  redemption fail.
* After a stream drop the session goes `interrupted`. **Connect with QR** issues
  a new single-use code for the same session and `reconnects` increases when the
  new handshake succeeds. A QR session never falls back to ADB.
* The screen stream and control frames use TLS 1.2 or newer. Each enrollment
  creates a new self-signed ECDSA P-256 certificate, valid for one day, and
  puts its SHA-256 fingerprint in the QR code. The agent pins that fingerprint
  and rejects a different certificate, so screen data is not sent in clear
  text. Tokens in the hello frame are still checked; TLS does not replace them.
* The enrollment redemption call (`POST /api/remote/enrollment/redeem`) uses
  the configured workstation endpoint. That web app is HTTP by default, so use
  `PENROSE_WORKSTATION_URL=https://...` or a trusted LAN if the enrollment
  token must also be encrypted in transit. There is no cloud relay.
* QR-only sessions do not offer ADB-only input, screenshots or screenrecord
  evidence. The workstation UI disables those controls and says why.

Firewall and network requirements:

* Both devices on the same LAN/VLAN, with client isolation off.
* Allow inbound TCP to the Python process on the private network profile. The LAN
  listener port is random per enrollment; the workstation port is usually 8765
  or 8766. Add a separate inbound TCP rule for the workstation port (for example
  8765) if the phone times out; on Windows this rule fixed a phone timeout even
  when the program rule was present. Restrict both rules to `LocalSubnet`.
* `GET /api/remote/status` returns `lan_addresses`, and the QR panel shows the
  URL to use. A `409` says which LAN URL to open when the browser used
  `localhost`.

## 4. Permissions and deployment

### 4.1 Android manifest

```xml
<uses-sdk android:minSdkVersion="29" android:targetSdkVersion="34" />
<uses-permission android:name="android.permission.INTERNET" />
<uses-permission android:name="android.permission.ACCESS_NETWORK_STATE" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE" />
<uses-permission android:name="android.permission.FOREGROUND_SERVICE_MEDIA_PROJECTION" />
<uses-permission android:name="android.permission.POST_NOTIFICATIONS" />
```

`INTERNET` is needed for the QR redemption and the LAN stream;
`ACCESS_NETWORK_STATE` only reports whether a network is present and its type.
Both are normal install-time permissions. The agent requests **no** location,
phone-state, SMS, storage, accessibility or root permission, and it declares no
`CAMERA` permission because it only lists camera identifiers, not camera images.
`MainActivity` is exported only for the `penrose://enroll` deep link. It cannot
inject input, read device serials or run as root. It exposes one non-exported
service and one abstract local socket.

The hello frame also carries a bounded hardware profile from public Android APIs:
Build fingerprint, ABI list, SDK level, SoC manufacturer/model (API 31+), battery
level/status/plugged/charging/health/temperature/voltage (where the sticky
broadcast is readable), data-partition storage totals, memory totals, thermal
status, active network transport, camera count and sensor count. Fields Android
does not expose stay empty and the workstation shows "not reported". No serial,
IMEI, MAC address, SSID or account data is collected.

### 4.2 Build (no Gradle)

```powershell
pwsh -File scripts/build_android_agent.ps1
```

The script uses `aapt2`, `d8`, `zipalign` and `apksigner` from the installed
build-tools plus `javac --release 8 -classpath <android.jar>` (the `--release`
flag is required so lambdas compile correctly). Output:
`android/penrose-agent/build/penrose-agent.apk`.

The build signs with a **local debug keystore** created on first build
(`android/penrose-agent/build/penrose-debug.keystore`, store/key pass `android`,
alias `penrose`). This is for laboratory sideloading only. **Production must
supply its own signing configuration.**

### 4.3 Server configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `PENROSE_PHASE24_REMOTE_WORKSTATION` | unset (off) | `1/true/yes/on` enables the phase for the process |
| `PENROSE_REMOTE_ADB_PATH` | `adb` on PATH | explicit ADB executable |
| `PENROSE_REMOTE_AGENT_APK` | repo build path | agent APK to install |
| `PENROSE_REMOTE_MAX_SESSIONS` | `2` | concurrent sessions (1–4) |
| `PENROSE_REMOTE_INPUT_PER_SECOND` | `20` | per-session input rate (1–60) |
| `PENROSE_REMOTE_BITRATE` | `4000000` | default video bitrate (0.5–20 Mbps) |
| `PENROSE_REMOTE_FPS` | `30` | default frame rate (5–60) |

Evidence is written under the workstation data directory
(`data/remote_workstation/`) unless a different `evidence_root` is supplied in
code.

The flag is read once at process start. When off, every `/api/remote/*` device
action returns HTTP `409` and the UI shows the disabled state; discovery and
status still report why.

### 4.4 Install and launch

The workstation installs the agent automatically when mirroring starts
(`adb install -r`), then launches it with typed extras:

```
adb shell am start -W -n lab.penrose.remoteagent/.MainActivity \
  --es penrose_session_token <token> \
  --es penrose_session_id <id> \
  --ei penrose_bitrate <bps> \
  --ei penrose_fps <fps>
```

The handset then shows the **MediaProjection consent dialog**. The session stays
`awaiting_consent`/`starting` until the operator approves it on the device.

---

## 5. USB and wireless setup

### 5.1 USB ADB

1. Enable Developer options → USB debugging.
2. Connect the cable; accept the host RSA prompt on the handset.
3. `adb devices -l` shows the serial in state `device` (normalised by Penrose to
   `authorized`, transport `usb_adb`).

### 5.2 Wireless ADB (pairing vs connected)

These are deliberately distinct states:

| State | Meaning | How it is detected |
| --- | --- | --- |
| pairing (`paired_not_connected`) | the handset advertises `_adb-tls-pairing._tcp` | mDNS pairing service present, no connect service |
| connected (`connected`) | the handset advertises `_adb-tls-connect._tcp` and appears in `adb devices` | mDNS connect service + serial present |

Setup:

1. On the handset: Developer options → Wireless debugging → **Pair device with
   pairing code**.
2. Pair once: `adb pair <ip>:<pair-port> <six-digit-code>`.
3. Connect: `adb connect <ip>:<connect-port>` (or automatic mDNS discovery).
4. Penrose lists the device with `connection: wireless`, `transport: wifi_adb`,
   `pairing: connected`.

Penrose never exposes ADB to the public internet and never requires a cloud
relay. Wireless ADB is expected to be used on a trusted local network.

---

## 6. Security model

| Control | Implementation |
| --- | --- |
| Explicit consent | `connect(..., consent=True)` is required; the MediaProjection dialog is shown on the device; no capture without it |
| Feature gating | flag off ⇒ `RemoteFeatureDisabled` ⇒ HTTP `409` for all device actions |
| RBAC | view = `diagnostics.view`; control/start/stop/input/evidence capture = `diagnostics.run` |
| Session ownership | only the technician who created a session may drive it, stop it, or mint tickets (`SessionOwnershipError` otherwise) |
| Stream authentication | single-use, 60-second stream ticket (POST `…/stream-ticket`), redeemed on the WebSocket `?ticket=`; the durable session token is never placed in a URL |
| Token binding | agent hello carries the SHA-256 token digest, compared with `secrets.compare_digest` |
| QR LAN encryption | TLS 1.2+ with a fresh self-signed certificate per enrollment; the agent pins the SHA-256 fingerprint from the QR code, so the hello token checks run inside the encrypted channel |
| Replay protection | monotonic per-session `seq`; reusing or regressing a sequence is rejected |
| Rate limiting | per-session input budget (`PENROSE_REMOTE_INPUT_PER_SECOND`); snapshot fallback is separately throttled |
| No shell interpolation | input uses typed argument arrays; text is ASCII base64 + `base64 -d`; non-ASCII is rejected |
| Safe power | `power` requires `confirm: true` and is audited |
| Audit | every session transition, input, screenshot and recording is recorded with actor/role/outcome |
| No secure-screen bypass | protected windows appear black; the agent never disables FLAG_SECURE or elevation |
| Clean teardown | forward removal, force-stop, rotation restore, recording stop |

### 6.1 Input command surface

| Kind | Fields | Transport |
| --- | --- | --- |
| `tap` | `x`, `y` (normalised), `generation`, `seq` | `adb shell input tap x y` |
| `longpress` | `x`, `y`, `duration_ms` | `adb shell input swipe x y x y <ms>` |
| `swipe` | `x`, `y`, `to_x`, `to_y`, `duration_ms` | `adb shell input swipe x1 y1 x2 y2 <ms>` |
| `scroll` | `direction` (`up/down/left/right`) | `adb shell input swipe …` |
| `key` | `key` (`back/home/recent/enter/delete/volume_up/volume_down/power/wake`) | `adb shell input keyevent KEYCODE_*` |
| `text` | `text` (ASCII, ≤200) | base64 → `adb shell input text "$(echo … | base64 -d)"` |
| `rotate` | `rotation` (`0..3`) | `adb shell settings put system user_rotation` + keyframe |
| `power` | `confirm: true` | `adb shell input keyevent KEYCODE_POWER` |

Coordinates are normalised `0..1` and checked against the **current** stream
generation; a stale generation, letterbox point, NaN or out-of-range value is
rejected rather than clamped.

---

## 7. Coordinate mapping

`mapping.py` is pure and fully unit-tested:

- **contain** (default): letterbox the frame, reject taps in the bars.
- **cover**: fill the canvas, reject taps outside the visible frame.
- **zoom/pan**: scale and offset the content rect; the same rejection rules
  apply.
- **rotation**: `panel_dimensions` swaps width/height for rotations 1 and 3, so
  a landscape stream maps to a landscape panel.
- **stale generation**: coordinates captured for an old stream generation are
  rejected, preventing a tap from landing after a rotation/reconnect.

`device_point` scales from the displayed rect to the **physical panel**
(`panel_width`/`panel_height` from hello), not the encoded frame size.

---

## 8. Evidence contract

Screenshots and recordings are real device artefacts.

| Artefact | Method | Media type |
| --- | --- | --- |
| Screenshot | `adb exec-out screencap -p` (PNG decoded and validated) | `image/png` |
| Recording | device-native `adb shell screenrecord` (MP4), then `adb pull` | `video/mp4` |
| Live mirror | H.264 access units via `PNR1` (not saved as evidence) | — |

`screenrecord` is used **only** for a user-initiated recording, never as the
live mirror.

Every evidence record has:

- `evidence_id` (`ev-<UTC>-<hex>`), `kind`, `media_type`, `file`, `size_bytes`,
  `sha256`;
- `captured_at`, `duration_seconds`, `source`, `capture_method`,
  `stream_active`;
- `session_id`, `device`, `operator`, `case_reference`,
  `diagnostic_session_id`;
- an `evidence_contract` with `observation`, `confidence`, `reason`,
  `diagnostic_status: not_a_hardware_diagnosis`, and `limitations`
  (screen observation ≠ hardware fault; secure windows may be black; stream
  pixels are advisory).

Files are stored under `<evidence_root>/<session_id>/` with a JSON sidecar. The
case reference is validated (`[A-Za-z0-9._-]{1,64}`) and rejected if it could
escape the directory. `GET /api/remote/evidence/{id}/file` serves the bytes with
`Cache-Control: no-store`.

The screenshot fallback (when WebCodecs is unavailable) returns a `data:` PNG
preview that is **not** saved as evidence and is rate-limited.

---

## 9. Testing evidence

Evidence is split into three tiers. This section never upgrades a weaker tier
into a stronger one.

### 9.1 Automated (runs everywhere)

`tests/test_phase24_remote_workstation.py` — **26 tests, all passing**
(`python -m pytest tests/test_phase24_remote_workstation.py`).

| # | Required scenario | Test |
| --- | --- | --- |
| 1 | Feature flag off blocks every action | `test_flag_off_blocks_every_action` |
| 2 | USB/wireless discovery + identity + state | `test_discovery_usb_and_wireless_serials` |
| 3 | Pairing vs connected distinction | `test_pairing_state_distinguishes_pairing_from_connected` |
| 4 | Explicit consent required | `test_consent_is_required_before_connect` |
| 5 | RBAC/ownership + replay + rate limit | `test_ownership_and_input_replay_are_enforced` |
| 6 | Agent install/start with typed extras | `test_start_installs_and_starts_agent_with_typed_extras` |
| 7 | Hello keeps encoded vs panel size | `test_hello_validates_panel_independently_of_frame` |
| 8 | Token binding + single-use ticket | `test_stream_token_binding_and_ticket_single_use` |
| 9 | Portrait containment | `test_mapping_portrait_containment` |
| 10 | Landscape/rotation panel swap | `test_mapping_landscape_rotation` |
| 11 | Letterbox + stale generation rejection | `test_mapping_rejects_letterbox_and_stale_generation` |
| 12 | Zoom/cover mapping | `test_mapping_zoom_and_cover` |
| 13 | Tap/long-press/swipe dispatch | `test_pointer_input_is_mapped_and_dispatched` |
| 14 | Text is base64-typed, rejects non-ASCII | `test_text_input_is_base64_typed_and_rejects_unicode` |
| 15 | Keys/scroll/rotate/volume | `test_key_scroll_rotate_and_volume_input` |
| 16 | Safe power confirmation | `test_power_input_requires_confirmation` |
| 17 | Screenshot PNG evidence | `test_screenshot_is_real_png_evidence` |
| 18 | Recording MP4 evidence | `test_recording_is_device_native_mp4_evidence` |
| 19 | Reconnect/keyframe recovery | `test_refresh_reattaches_after_disconnect` |
| 20 | Clean teardown | `test_stop_cleans_up_every_device_resource` |
| + | Fallback preview rate limit | `test_fallback_preview_is_rate_limited_and_not_evidence` |
| + | Protocol framing limits | `test_protocol_framing_round_trip_and_limits` |
| + | Typed ADB args, no shell | `test_typed_adb_arguments_reject_shell_interpretation` |
| + | HTTP API contract | `test_api_contract_for_a_live_session` |
| + | Flag-off API `409` | `test_api_feature_flag_off_returns_conflict` |
| + | Workstation page served | `test_remote_workstation_page_is_served` |

QR flow coverage (PR #59 follow-up):

* `tests/test_remote_workstation_qr_enrollment.py` - 5 tests (token, single use,
  expiry, cancel, supersede, required SHA-256 TLS fingerprint).
* `tests/test_remote_workstation_lan_transport.py` - 4 tests (socket adoption,
  session mismatch, listener accept/close, TLS listener with pinned client and
  plaintext rejection).
* `tests/test_remote_workstation_qr_flow.py` - 10 tests. Real loopback TCP
  sockets, real TLS handshakes and the real `MirrorStream` handshake:
  pending-until-handshake, wrong token rejected then listener retried, TLS
  certificate fingerprint in the QR payload and deep link, plaintext and wrong
  pin rejection while token checks stay active, identity profile stored from
  hello, reconnect with a new QR after a stream drop, cancel/stop close the
  listener and invalidate tokens, listener deadline, LAN address filtering,
  hello profile bounds, HTTP QR routes end to end (create, redeem, status,
  single-use redeem, TLS handshake, stop), workstation UI and Android static
  checks.

Original Phase 24 full-suite baseline: **379 passed, 1 skipped, 1 pre-existing
environmental failure**
(`test_phase12_dashboard` asserts no device; a real handset is connected).
`ruff check app tests` passes; `python -m compileall -q app` passes; migration
head was `008_device_history (head)` at Phase 24 completion (Phase 26 adds
`009_email_registrations`).

### 9.2 Simulated ADB / emulator

The tests above use an injected `FakeADB` transport and a `FakeStream` capture
agent. They prove **orchestration, argument typing, state transitions and
evidence contract** without a handset. They do **not** prove pixels, codec
correctness or real input delivery.

### 9.3 Physical device

See [§9.4](#94-physical-run-log). Until a run appears there, this phase makes
**no** physical verification claim.

### 9.4 Physical run log

> Status: **blocked / pending on-handset approval of the MediaProjection consent
> dialog.**

**Build 2026-12-16 (TLS).** The agent was rebuilt with
`scripts/build_android_agent.ps1` after adding `TlsPin.java`. Output
`android/penrose-agent/build/penrose-agent.apk` (33,169 bytes, sha256
`58c5f97c35618e7f469e48ccd52c63c7ee0878390ff731a9fc3ca4a0b72a1657`), signed
with the same local lab key. TLS stream tests passed on loopback sockets; no
handset was available, so phone-side TLS acceptance is still unverified on
hardware.

**Attempt 2026-12-15.** The agent was rebuilt with `scripts/build_android_agent.ps1`
against build-tools 36.0.0 / platform android-36. Output
`android/penrose-agent/build/penrose-agent.apk` (29,073 bytes, sha256
`c41589d89d4b9608e81fb7bdf5dd342be6c623f8095a4ec3fe5478c92bc4d099`), signed
with the local lab key (certificate sha256 `90377a2a...e34471b39`). `aapt2 dump
badging` confirms package `lab.penrose.remoteagent`, minSdk 29, targetSdk 34,
the five normal permissions above and the `penrose://enroll` intent filter. No
handset was attached to this workstation, so install, QR scan, consent and first
frame remain unverified on hardware. The QR flow is verified only with real
loopback sockets and the real handshake in the automated tests.

**Attempt 2026-12-10.** After the implementation commit, `adb kill-server &&
adb start-server` reported an empty device list and `adb mdns services` returned
no services. The previously observed wireless handset
(`SM-M135FU`, serial `adb-RZ8W408X4SH-…._adb-tls-connect._tcp`) was no longer
reachable, so no install, consent, frame, input or evidence could be produced in
this run. No physical verification is claimed. To unblock: reconnect the handset
by USB or wireless ADB, confirm `adb devices -l` shows it, then repeat the
operator quick start (§10) and record the results here.

Baseline device observed during development (discovery only, no mirror claim):
Samsung `SM-M135FU`, Android 14 / API 34, `armeabi-v7a`, 1080×2408 @ 450 dpi,
wireless ADB serial `adb-RZ8W408X4SH-…._adb-tls-connect._tcp`, state `device`
(normalised `authorized`). Live discovery via `RemoteWorkstationService.devices()`
returned exactly this device.

The live mirror + input + screenshot/recording run requires an operator to press
**Start now** on the handset consent dialog. When performed, record here:

- agent APK size/SHA-256 and `adb install` result;
- consent approval timestamp;
- first live frame (encoded size, rotation, fps, latency);
- one confirmed tap and its observed effect;
- clean stop (forward removed, agent stopped, rotation restored);
- real screenshot + recording: evidence id, size, SHA-256, and how they were
  opened.

---

## 10. Operator quick start

1. Set `PENROSE_PHASE24_REMOTE_WORKSTATION=1` and restart the server.
2. Build the agent: `pwsh -File scripts/build_android_agent.ps1`.
3. Connect the handset (USB or wireless) and confirm `adb devices -l`.
4. Open `http://127.0.0.1:8765/remote-workstation`.
5. Select the device, tick consent, **Open session**, then **Start mirroring**.
6. Approve the on-device MediaProjection dialog.
7. Drive the handset in the mock-up; capture a screenshot/recording with a case
   reference.
8. **Stop** the session; verify the notification disappears and the forward is
   gone (`adb forward --list`).

---

## 11. Troubleshooting

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `409` "disabled" | flag off | set `PENROSE_PHASE24_REMOTE_WORKSTATION=1`, restart |
| Device missing | unauthorized / offline / no ADB | accept RSA prompt, `adb kill-server && adb start-server` |
| Wireless shows pairing, not connected | only `_adb-tls-pairing` advertised | pair, then connect; check same subnet |
| Session stuck `awaiting_consent` | dialog not approved | approve on the handset |
| Black mirror | secure window / DRM / protected app | expected; not a fault, not bypassed |
| Stream connects then drops | rotation/display change | auto keyframe + reconnect; check `stats` |
| `adb forward` fails | port in use / stale forward | `adb forward --remove-all` and retry |
| Text missing characters | non-ASCII rejected by design | use ASCII; non-ASCII is refused, not mangled |
| Recording missing | `screenrecord` limit reached | keep ≤ 180 s (configurable) and stop cleanly |
| Evidence 404 | wrong id or session pruned | list `/api/remote/evidence` |
| QR `409` "LAN-reachable workstation URL" | browser opened via `localhost` | open `http://<lan-ip>:8765/remote-workstation` or set `PENROSE_WORKSTATION_URL` |
| QR phone cannot reach the workstation | firewall, different network, client isolation | allow inbound TCP for Python on the private network, keep both on the same LAN, check `lan_addresses` in `/api/remote/status` |
| QR attempt expired | 180 s lifetime passed | press **Regenerate QR** |
| QR session `interrupted` | phone closed the stream or the agent went to the background | press **Connect with QR** for a new code; the session keeps its case reference |
| QR-only input, screenshot or recording is disabled | those paths use ADB | expected; use a USB or wireless ADB session for input and evidence |
| Phone says "Could not reach workstation" | phone used a stale or wrong LAN address | check the phone is on the same Wi-Fi and the URL shown in the QR panel opens from the phone browser |
| QR phone stops after consent, no stream | TLS pin mismatch or expired old QR | scan a fresh QR from the same workstation session; each QR carries its own certificate fingerprint |

---

## 12. Development setup

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .          # or: pip install pytest>=8.0
.\.venv\Scripts\python.exe -m alembic upgrade head      # Phase 24 head: 008_device_history (Phase 26: 009_email_registrations)
.\.venv\Scripts\python.exe -m pytest -q
ruff check app tests
pwsh -File scripts/build_android_agent.ps1              # agent APK
```

Toolchain used for the agent build: JDK 21, Android SDK build-tools 36.0.0,
platform `android-36` (the manifest targets 34; the SDK build tools compile
against the installed platform).

---

## 13. Licence inventory

| Component | Licence | Notes |
| --- | --- | --- |
| Penrose Phase 24 code (host + agent + UI + tests) | same as repository (see `LICENSE`) | original work |
| Android platform APIs (MediaProjection, MediaCodec, `LocalServerSocket`) | Android SDK / Apache-2.0 | platform APIs, not redistributed |
| JDK / Android SDK build tools (`aapt2`, `d8`, `zipalign`, `apksigner`) | Oracle JDK / Android SDK terms | build-time only, not redistributed |
| `adb` | Android SDK, Apache-2.0 | invoked from the operator's installed SDK; not vendored |
| Browser WebCodecs | W3C API | native browser capability, no library |
| scrcpy | — | **not used, not vendored** |
| Third-party Java libraries | — | **none** |

No external mirroring application is copied, renamed, wrapped or required.

---

## 14. Limitations and out of scope

**Limitations**

- MediaProjection consent is required for every agent launch.
- Secure/DRM windows render black; the agent never bypasses them.
- Text input is ASCII-only (base64 + `base64 -d`); non-ASCII is rejected.
- No audio capture or audio forwarding.
- One stream per device; `max_sessions` bounds concurrency (default 2).
- `screenrecord` recording is capped (default 180 s) and may vary by OEM codec.
- Low-FPS snapshot fallback is a preview, not a smooth mirror, and is not
  evidence.
- Wireless ADB is trusted-LAN only; latency depends on Wi-Fi.
- The debug signing key is for lab sideloading; production must supply its own.
- The QR screen stream and control frames use pinned TLS on the LAN. The
  enrollment redemption request uses the configured workstation URL, which is
  HTTP by default; there is no cloud relay. Certificate pinning is delivered by
  the QR code, so a QR code is a secret to protect.
- QR-only mode has no remote input, screenshot or screenrecord evidence because
  those paths use ADB. Live mirroring and identity reporting are available.
- The agent reports only public Android APIs. Protected values (serial, IMEI,
  exact battery health percentage, privileged temperatures) are not accessible
  to an ordinary app and are not promised.

**Out of scope**

- iOS devices.
- FRP/credential bypass, unlocking, rooting, flashing, bootloader operations.
- Hidden/surreptitious surveillance.
- Multi-device video walls.
- Public-internet ADB exposure or cloud relay.

---

## 15. Deliverable checklist

- [x] Pre-flight audit and ADR-24 (this document, §1).
- [x] Feature flag `PENROSE_PHASE24_REMOTE_WORKSTATION`, default off.
- [x] Penrose-owned agent, transport, protocol, input mapping, UI, evidence.
- [x] No separately installed scrcpy; no vendored external app; no
      `screenrecord` as the live mirror.
- [x] USB + wireless, pairing vs connected, identity/battery/rotation.
- [x] On-device consent, visible foreground notification, clean teardown.
- [x] H.264 MediaCodec stream, adaptive bitrate/fps, rotation, reconnect,
      metrics.
- [x] Three-panel workstation with interactive handset mock-up.
- [x] Full input set + safe power confirmation + typed arguments.
- [x] Real screenshot/recording evidence with contract and case reference.
- [x] Security model (consent, RBAC, ownership, tickets, replay, rate limit).
- [x] 26 automated tests covering the 20 required scenarios.
- [x] Licence inventory and limitations.
- [ ] Physical-device run (agent install + consent + first frame + tap +
      screenshot/recording) — **pending**, recorded in §9.4 when performed.
- [x] Merge to `main` — authorised 2026-12-10 (physical run still pending).
- [x] QR LAN enrollment: single-use 180 s token, pending until authenticated
      handshake, listener retry after stray handshakes, reconnect with a new QR
      after a drop, cancel/stop close the listener and invalidate tokens.
- [x] Agent hardware identity profile from public Android APIs, bounded on the
      host, shown in the workstation and Hardware Intelligence panel.
- [x] Agent APK rebuilt and signed with the local lab key (2026-12-15).
- [x] QR LAN stream encrypted with TLS 1.2+ and a per-enrollment pin in the QR
      code; hello token digest and session checks kept; APK rebuilt (2026-12-16).
- [ ] Physical QR scan, consent and first live frame on a handset — **pending**
      (recorded in §9.4 when performed).
