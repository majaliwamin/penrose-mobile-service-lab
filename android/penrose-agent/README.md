# Penrose remote capture agent (Phase 24)

This directory contains the Penrose-owned Android capture agent. It is a small
Java application built against the installed Android SDK. Gradle is not
required; `scripts/build_android_agent.ps1` compiles it with the SDK build
tools.

## What it does

1. `MainActivity` requests the platform MediaProjection consent dialog.
2. `CaptureService` runs a visible foreground service of type
   `mediaProjection` and opens the local abstract socket
   `penrose24_capture`.
3. `AgentServer` accepts one connection from the workstation through
   `adb forward`, sends the `penrose-mirror/1` hello frame (bound to the
   session token digest) and streams H.264 access units.
4. `EncoderPipeline` uses MediaCodec/MediaProjection to produce Annex B
   H.264, restarts on rotation or display changes and honours bitrate,
   frame-rate and keyframe requests.

The agent never injects input events. Input is sent by the Penrose host as
typed `adb shell input` argument vectors, which keeps the agent free of
accessibility or root privileges. The agent never hides the foreground
notification and never bypasses secure windows.

## Build

```powershell
pwsh -File scripts/build_android_agent.ps1
```

Output: `android/penrose-agent/build/penrose-agent.apk` (signed with a local
debug keystore created on first build). The host picks this file up
automatically or from `PENROSE_REMOTE_AGENT_APK`.

## Install

The workstation installs the agent automatically when mirroring starts. For a
manual check:

```powershell
adb install -r android/penrose-agent/build/penrose-agent.apk
```


## Find My Phone (Phase 26 foundation)

The same Penrose-owned APK now includes a separate **Penrose Find My Phone**
launcher activity and a visible Android location foreground service. It is
independent of the screen-mirroring consent flow.

1. Build the APK using `pwsh -File scripts/build_android_agent.ps1`.
2. Install `android/penrose-agent/build/penrose-agent.apk` on the phone.
3. In the Penrose dashboard, sign in and open **Find My Phone**.
4. Register the phone. Copy the eight-digit pairing code before its 10-minute
   expiry.
5. Open **Penrose Find My Phone** on the handset. Enter the HTTPS Penrose API
   base URL and the pairing code, then approve Android location permission.
6. Keep the visible Penrose location notification enabled. The agent reports
   fixes when Android supplies them and sends periodic heartbeats.

The phone must be able to reach the configured API URL over HTTPS. A server
bound only to `127.0.0.1` on a workstation is not reachable from the phone.
Use a properly secured HTTPS deployment or reverse proxy; do not expose the
service directly over unencrypted public HTTP.

Location reporting requires the agent to remain installed, the device to have
network and location availability, and Android not to force-stop or revoke the
agent. Uninstalling the agent, force-stopping it, or revoking permission stops
future reporting. This does not provide carrier-level or post-uninstall
tracking. The service does not modify Samsung firmware, use IMEI tracking, or
depend on Google's Find My Device service.
