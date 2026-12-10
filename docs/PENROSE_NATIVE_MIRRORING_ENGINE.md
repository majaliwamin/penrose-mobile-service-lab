# Penrose Native Device Mirroring Engine

Status: architecture decision and implementation plan  
Target: Penrose-owned source code; no separately installed scrcpy executable  
Upstream project: https://github.com/Genymobile/scrcpy  
Initial source baseline: scrcpy v5.0.1, commit `a60891aea193d92e7e5c3942700eca63f9d19a5f` (annotated tag `v5.0.1`)  
Upstream licence: Apache License 2.0 (verify and preserve the exact notices for every imported file)

## Decision

Penrose will not launch an externally installed `scrcpy` executable and will not make the technician install scrcpy independently. The current Phase 25/PR #46 executable-launch approach is a prototype only and is not the target architecture.

Penrose will maintain a first-party mirroring subsystem in this repository. Relevant scrcpy source will be studied and selectively incorporated, modified and maintained inside the Penrose source tree, with upstream attribution, licence text and a record of modifications. The implementation must not misrepresent an unmodified upstream binary as Penrose code.

## Product architecture

1. **Penrose Device Engine (technician computer):** a Penrose-owned local process/library responsible for device discovery, ADB transport/session management, starting the Android-side capture service, receiving encoded frames, decoding and lifecycle management. It is developed and released as part of Penrose, not installed as a separate scrcpy product.
2. **Android capture endpoint:** source-derived Android server code runs on an authorised, booted Android device for the duration of an explicitly approved session. It captures and encodes the display and accepts only permitted input-control messages.
3. **Browser presentation:** Penrose's diagnostic workspace renders a real-time stream inside the page. A native desktop window is not an acceptable substitute for the embedded workspace.
4. **Remote technician access:** the computer physically connected to the phone acts as the device gateway. An authenticated remote technician connects to that gateway through an encrypted, short-lived session. The hosted Penrose service must never pretend that it can access USB devices attached to a different computer.
5. **Diagnostic integration:** sessions are tied to a device record and diagnostic case; screenshots and observations are timestamped and explicitly saved. A live image is not itself proof of a hardware fault.
6. **Dead-phone fallback:** if the phone cannot boot or establish the capture endpoint, the session reports that live mirroring is unavailable and directs the technician to the evidence-led dead-phone workflow.

## Source and dependency policy

- No runtime requirement for a separately installed `scrcpy` executable.
- Do not copy upstream code without its applicable copyright and licence notices.
- Maintain `UPSTREAM.md` with upstream repository, pinned commit/tag, imported paths, local modifications and update procedure.
- Audit the licence of each imported component and every transitive native dependency before redistribution.
- Build native components from source in Penrose's build/release pipeline. Do not assume that source integration makes platform toolchains or libraries disappear.
- Prefer Penrose-managed ADB transport and device-session code. Any remaining external platform prerequisite must be explicitly justified, minimized and surfaced as a Penrose-managed capability—not hidden as a technician setup instruction.
- Keep secrets, pairing credentials, device serials and video frames out of ordinary logs.

## Security requirements

- Require customer consent and technician authorization before opening a session.
- Default to view-only; input control requires a separate explicit opt-in.
- Bind each session to one verified device and one authenticated technician session.
- Use short-lived session credentials, encrypted transport, origin checks, replay protection, rate limits and explicit session termination.
- Never expose an unauthenticated ADB socket or arbitrary command execution through the relay.
- Do not bypass Android lock screens, ownership protections or debugging authorization.
- Audit start, stop, control enablement, screenshot capture and remote participant changes without logging screen contents.

## Implementation sequence

### M1 — Upstream source and build audit
- Pin an upstream scrcpy revision.
- Map Android server, host client, ADB transport, video codec, input, audio and platform-specific dependencies.
- Verify Apache-2.0 notices and dependency licences.
- Decide which upstream components can be reused directly and which require a Penrose implementation.
- Produce a reproducible source build on Windows first, then Linux and macOS.

### M2 — Penrose-owned device transport
- Implement a typed transport abstraction for USB ADB and paired wireless ADB.
- Replace the external executable launch in PR #46.
- Add device freshness, authorization, single-session locking, cleanup and structured errors.
- Add integration tests using a fake ADB transport and hardware-in-the-loop test instructions.

### M3 — Embedded low-latency video
- Receive and decode real frames from the Android capture endpoint.
- Stream frames into the Penrose browser using a supported low-latency media transport (WebRTC preferred).
- Add reconnect, backpressure, resolution/bitrate adaptation and explicit no-frame diagnostics.
- Verify that the browser is rendering live device frames, not a recording or placeholder.

### M4 — Remote technician gateway
- Pair a local Penrose Device Engine with the user's Penrose account.
- Establish authenticated, encrypted remote sessions through a relay.
- Ensure the USB-connected computer remains the actual device host.
- Add consent, revoke, expiry and audit controls.

### M5 — Diagnostic workflow integration
- Link live sessions to the existing diagnostic case and detected model.
- Add screenshot capture, annotation and evidence provenance.
- Keep component-fault conclusions dependent on corroborating evidence.

## Acceptance criteria

- A clean Penrose installation does not require a separate scrcpy installation.
- Penrose builds its mirroring engine from maintained source code.
- USB and already-paired wireless sessions work on a booted, authorized Android device.
- The live screen appears inside Penrose in a browser, not in a separate scrcpy window.
- A remote technician can view only through an explicitly paired, authorized local Penrose gateway.
- View-only is the default; remote control is separately consented.
- Session termination closes transport and revokes session credentials.
- A non-booting phone is clearly routed to dead-phone assessment, without fabricated screen output.
- CI covers protocol/state/security logic; physical-device tests are documented separately.

## Current prototype disposition

PR #46 currently launches an external scrcpy executable in a native desktop window. It is not the final implementation and must not be merged as the completed mirroring feature. Reuse only the valid Penrose API, authorization, audit and UI ideas after verifying them against the existing codebase. Replace the executable-launch service with the source-built Penrose engine.

## References

- scrcpy upstream: https://github.com/Genymobile/scrcpy
- Apache License 2.0: https://www.apache.org/licenses/LICENSE-2.0


## Initial upstream implementation audit (v5.0.1)

The upstream implementation is a multi-language system, not a single Python module or an MP3/video player:

- Android capture/control server: Java under `server/src/main/java/com/genymobile/scrcpy`; Gradle Android application build, compile SDK 36, minimum Android API 21.
- Host-side client: C under `app/src`, including ADB transport, socket/tunnel handling, demuxing, decoding, rendering and input handling.
- Host build: Meson; the upstream build declares FFmpeg libraries (`libavformat`, `libavcodec`, `libavutil`, `libswresample`), SDL3 and optional libusb, plus platform-specific graphics/decoder dependencies.
- The upstream README describes USB and TCP/IP transport, video and audio forwarding, and keyboard/mouse control. Penrose's first delivery will focus on video-only, view-only by default; audio and input control remain separately gated features.

This audit means a faithful source-derived implementation needs both an Android-side Java build and a host-side native build. It cannot be honestly delivered as a Python-only wrapper. M1 must produce a reproducible Windows build first, including an explicit dependency/licence inventory, before source files are imported or rewritten.


## Source integration progress

- Imported and adapted the pinned Android server source (91 Java files) and verified its Android API 36 build plus Java unit tests in GitHub Actions.
- Added `app/services/connectivity/native_mirroring.py` for consent-gated Penrose session lifecycle and one-time gateway authentication.
- Added `app/services/connectivity/penrose_mirror_protocol.py`, a bounded parser for the server's codec header, session metadata, codec-configuration packets, key-frame flags, timestamps and encoded video payloads. It handles H.264, H.265, AV1, VP8 and VP9 identifiers and rejects malformed, truncated or oversized packets.
- The parser is not a video decoder or WebRTC transport. No browser video is claimed until the host engine connects the ADB socket, decodes frames and negotiates the browser stream.


## M3 progress — encoded capture pipeline

- Added `app/services/connectivity/native_video_capture.py` as a Penrose-owned stream-consumption layer.
- The pipeline reads the real scrcpy-derived socket byte stream using the bounded protocol reader, reports codec/session metadata and forwards encoded packets to a caller-supplied decoder adapter.
- It tracks packet count, payload bytes, codec-configuration packets and key frames without retaining screen content.
- It propagates malformed-stream and decoder-callback errors to the session owner; the owner must close the underlying socket to interrupt a blocked read.
- Added tests for H.264 packet forwarding, codec configuration, key-frame accounting, resolution changes, oversized packets and stop behavior.
- This is an encoded-frame ingestion stage only. It does not yet open the Android socket, launch the server, decode frames, or deliver WebRTC/browser video. Those remain required before Penrose can claim live mirroring.


## M3 progress — Android server launch and ADB video socket

- Added `app/services/connectivity/native_android_server.py` to verify the source-built Android server artifact against a required SHA-256 build-manifest digest, stage it at a fixed Penrose path, and launch the pinned v5.0.1 server with generated per-session SCID.
- The launch command explicitly enforces video-only, audio-off and control-off defaults. It enables the server's forward-tunnel mode and startup marker; the server is not installed as a separate Android app.
- Extended the native ADB adapter with a bounded `localabstract:scrcpy_<scid>` stream open using the existing authenticated ADB transport. This is the direct ADB service connection to the Android LocalServerSocket; it does not invoke `adb forward` or an external ADB executable.
- The launcher validates the startup marker and consumes the 64-byte device-name metadata field before handing the stream to the encoded-video parser. This ordering is required by the Android server's actual stream handshake.
- Added launcher tests for digest mismatch, invalid process IDs, startup-marker failures, view-only arguments, device metadata and process cleanup.
- The current stream adapter uses private multiplexing primitives from the pinned `adb-shell` dependency; this is isolated behind Penrose's adapter and needs a real USB-device soak test before production use.
- Still outstanding: package the reproducible Android artifact and digest manifest into Penrose releases, run the full Python test/lint workflows, validate the ADB stream against a physical Android phone, decode H.264 frames, and deliver them to the browser over WebRTC. No live browser mirroring is claimed yet.

- Added a Gradle packaging task that builds the Android server from the pinned Java source, writes a Penrose-named `penrose-server.jar` app_process payload, and generates its SHA-256 manifest. CI verifies the digest and publishes the build output as a short-lived workflow artifact for Penrose packaging; no standalone scrcpy executable is produced or required.
