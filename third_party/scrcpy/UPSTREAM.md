# Upstream source provenance

This directory contains source files copied from the official scrcpy project.

- Project: https://github.com/Genymobile/scrcpy
- Version: v5.0.1
- Commit: a60891aea193d92e7e5c3942700eca63f9d19a5f
- Imported scope: Android server source, Android manifest/AIDL, and original server build metadata.
- Imported source: all 91 Android server Java source files, Android manifest, both AIDL interfaces, and the upstream Gradle/ProGuard/Meson server build metadata.
- Local modifications: `Options.java` defaults audio and control to disabled; `Options.applyPenroseSessionPolicy()` forces audio off; `Server.java` applies this policy before starting capture. Control remains possible only when the host explicitly sets `control=true` after Penrose authorization. These modifications are covered by `PenroseSessionPolicyTest.java`.
- The upstream host C client has not yet been imported or replaced. The current repository does not yet contain a functioning video transport or browser stream.
- Licence: Apache License 2.0. See `LICENSE` in this directory.

Penrose-specific integration and modifications will be maintained separately and recorded here. Do not remove upstream copyright headers. When modifying imported files, document the change and retain required attribution and licence notices. Audit transitive build dependencies independently before distributing compiled artifacts.


## Android server build

The imported Android server module is built from source with the pinned Gradle wrapper and Android API 36. From the repository root:

```powershell
.\third_party\scrcpy\gradlew.bat -p third_party\scrcpy :server:test :server:assembleRelease
```

The Android server artifact is produced at `third_party/scrcpy/server/build/outputs/apk/release/server-release-unsigned.apk`. This APK is a transport payload containing the server code; it is not a user-installed Penrose or scrcpy app. The Android server is pushed for the duration of an authorized ADB session and is removed/cleaned up according to the upstream lifecycle.

The initial Penrose patch keeps the upstream Android package namespace for compatibility with the source-derived protocol. The server is modified to default to video-only and view-only operation, and Penrose forces audio off before capture starts. The host engine must explicitly request control only after a separately consented and authorized session.

The upstream native C desktop client has not been imported into Penrose. Penrose's next source work is the host-side transport/decoder/stream bridge; the native desktop SDL window must not be used as the browser presentation layer.


## Penrose host-side protocol work

Penrose now contains a separately authored, bounded Python reader at `app/services/connectivity/penrose_mirror_protocol.py`. It parses the wire framing emitted by the imported `Streamer.java` implementation (codec identifier, 12-byte session metadata, and 12-byte packet metadata). This is Penrose code, not copied upstream code. It does not decode video, establish ADB sockets or deliver frames to a browser yet.
