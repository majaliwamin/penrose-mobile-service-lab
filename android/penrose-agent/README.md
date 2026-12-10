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
