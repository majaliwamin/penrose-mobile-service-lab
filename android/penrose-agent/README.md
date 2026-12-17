# Penrose remote capture agent (Phase 24)

This directory contains the Penrose-owned Android capture agent. It is a small
Java application built against the installed Android SDK. Gradle is not
required; `scripts/build_android_agent.ps1` compiles it with the SDK build
tools.

## What it does

1. **ADB launch:** `MainActivity` requests the platform MediaProjection consent
   dialog, then `CaptureService` runs a visible foreground service of type
   `mediaProjection` and opens the local abstract socket `penrose24_capture`.
   `AgentServer` accepts one connection through `adb forward`, sends the
   `penrose-mirror/1` hello (bound to the session token digest) and streams
   H.264 access units from `EncoderPipeline` (MediaCodec/MediaProjection).
2. **QR launch:** a phone camera or QR scanner opens the
   `penrose://enroll?...` deep link. `EnrollmentClient` redeems the single-use
   token at the workstation over HTTP, receives the session id, session token,
   LAN host/port and TLS fingerprint, then the same consent and capture flow
   connects to that LAN listener instead of the abstract socket.
   `TlsPin` opens a TLS 1.2+ connection and accepts only the certificate whose
   SHA-256 fingerprint matches the `tls_fingerprint` value in the QR code and
   the redeem response. MediaProjection consent is still shown on the phone for
   every launch.
3. **Identity profile:** `DeviceProfile` adds bounded values from public Android
   APIs to the hello frame: Build fingerprint, ABI list, SDK level, SoC
   manufacturer/model (API 31+), battery level/status/plugged/charging/health/
   temperature/voltage where readable, data-partition storage, memory, thermal
   status, active network transport, camera count and sensor count. Values the
   platform does not expose stay empty; the agent never guesses. No serial,
   IMEI, MAC address, SSID or account data is collected.

The agent never injects input events. Input is sent by the Penrose host as
typed `adb shell input` argument vectors, which keeps the agent free of
accessibility or root privileges. The agent never hides the foreground
notification and never bypasses secure windows. QR-only sessions do not offer
host input or ADB-based screenshot/recording evidence.

## Permissions

`INTERNET`, `ACCESS_NETWORK_STATE`, `FOREGROUND_SERVICE`,
`FOREGROUND_SERVICE_MEDIA_PROJECTION`, `FOREGROUND_SERVICE_LOCATION`,
`ACCESS_FINE_LOCATION`, `ACCESS_COARSE_LOCATION` and `POST_NOTIFICATIONS`.
Location permissions are requested only when the owner explicitly starts
Find My Phone. Denying or revoking location permission prevents location
reporting; Browser Connect does not request location. There is no phone-state,
SMS, storage, camera or accessibility permission.

Supported range: Android 10 (API 29) and newer, target API 34. Newer Android
versions may restrict the sticky battery broadcast; the remaining battery
values still come from `BatteryManager`.

## Build

```powershell
pwsh -File scripts/build_android_agent.ps1
```

Output: `android/penrose-agent/build/penrose-agent.apk` (signed with a local
debug keystore created on first build). The host picks this file up
automatically or from `PENROSE_REMOTE_AGENT_APK`.

Toolchain used for the recorded build: JDK 21, Android SDK build-tools 36.0.0,
platform `android-36`. Recorded build (2026-12-16, TLS): 33,169 bytes, sha256
`58c5f97c35618e7f469e48ccd52c63c7ee0878390ff731a9fc3ca4a0b72a1657`.
Earlier build (2026-12-15, before TLS): 29,073 bytes, sha256
`c41589d89d4b9608e81fb7bdf5dd342be6c623f8095a4ec3fe5478c92bc4d099`.

## Install

The workstation installs the agent automatically when ADB mirroring starts. For
a manual install or QR testing:

```powershell
adb install -r android/penrose-agent/build/penrose-agent.apk
```

Then open the workstation using its configured HTTPS URL at
`/remote-workstation`, choose **Connect with Agent QR**, and scan the code with the phone camera (or any QR
scanner). Android opens Penrose Remote Agent, which redeems the code, asks for
screen-capture consent and connects. Both devices must be on the same LAN, and
the workstation firewall must allow inbound TCP for Python on the private
network. The QR redemption request uses the workstation HTTPS URL; the screen
stream that follows uses TLS with the certificate pinned in the QR code.
For a no-install connection, choose **Browser QR (no app)** instead; that
separate mode opens `/mobile-connect` and does not require this APK.

The debug signing key is for laboratory sideloading only.


## Find My Phone (opt-in)

The launcher activity is **Penrose Find My Phone**. To pair a phone, register
it from the signed-in Penrose dashboard and enter the one-time eight-digit
code plus the workstation's HTTPS URL. The code expires after ten minutes and
pairing attempts are rate-limited. The agent requests Android fine/coarse
location permission only after the owner initiates pairing. If permission is
granted, a visible location foreground service reports location at a
battery-conscious interval. The ongoing Android notification remains visible;
the owner can stop reporting from the app or Android settings.

The Find My Phone agent uses a distinct bearer token from the screen-capture
agent. Its HTTPS client rejects non-HTTPS URLs and redirects. Removing the
device from the owner dashboard revokes the token and deletes stored location
history. Browser-only QR pairing does not install this APK and does not enable
location reporting.

If a temporary Cloudflare Quick Tunnel URL changes, enter the new HTTPS URL in the app and tap **Save HTTPS server URL and reconnect**. The existing paired token is retained; you do not need to register a new device or generate another pairing code.
