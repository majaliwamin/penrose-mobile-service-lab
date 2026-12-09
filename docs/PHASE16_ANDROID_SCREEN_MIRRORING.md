# Phase 16 — Android screen mirroring

Penrose can launch a local **scrcpy** window for an Android device that is
already authorized in ADB. The first implementation intentionally opens a
native desktop window; it does not stream pixels into the browser UI.

## Requirements

- Android device already listed as `device` by `adb devices -l`.
- ADB available through the configured ADB path or `PATH`.
- scrcpy installed on the computer running the Penrose API, with
  `scrcpy.exe` available through `PATH`.
- A local Penrose API session with the connectivity connect permission.

On Windows, install scrcpy from the official project:
https://github.com/Genymobile/scrcpy

## Use

1. Start Penrose locally and open **Connectivity**.
2. Refresh the connectivity panel so authorized ADB targets are loaded.
3. Select the phone under **Live Android screen mirroring**.
4. Leave **Allow mouse and keyboard control** unchecked for view-only mirroring.
5. Select **Start screen mirror**. A native scrcpy window opens on the computer
   running Penrose.
6. Select **Stop screen mirror** to stop the child process managed by Penrose.
   Closing the scrcpy window also ends that process.

The service does not pair, connect, disconnect, or change ADB transport settings.
It checks the existing ADB device list before launch. Only one Penrose-managed
mirror can run at a time. On API shutdown, Penrose stops only the scrcpy process
it started.

## Interactive control

Interactive control is an explicit opt-in. The checkbox is unchecked by default
and the UI asks for confirmation before sending the request. The API additionally
requires the `diagnostics.run` permission when control is enabled. Users should
enable this only when they intend to send touch, mouse, and keyboard input to the
selected phone.

## Scope and limitations

- The mirror is a native scrcpy desktop window, not an embedded browser video
  panel. The browser and API must be on the same computer where the phone is
  connected or reachable through ADB.
- This feature does not install scrcpy or ADB automatically.
- It does not expose a remote screen stream over the network.
- The ADB serial is passed as a subprocess argument (never through a shell) and
  is not included in the audit target; the audit uses a masked target.
- Screen content itself is not recorded by Penrose.
- If the phone is offline, unauthorized, or disappears after discovery, the
  launch is rejected or scrcpy exits. Refresh ADB and retry.
