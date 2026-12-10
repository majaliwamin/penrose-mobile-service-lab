# Live Android screen mirroring

Penrose provides an explicit local screen-mirroring launcher using the official
[scrcpy](https://github.com/Genymobile/scrcpy) application.

## Host requirements

- Run Penrose API on the same Windows/Linux/macOS computer where the phone is
  connected and where the scrcpy window should appear.
- Install Android Platform Tools (ADB).
- Install the official scrcpy release and put `scrcpy` on PATH. Alternatively,
  set `PENROSE_SCRCPY_PATH` to the exact executable path before starting Penrose.
- The Android phone must be powered sufficiently to run Android, have USB
  debugging or Wireless Debugging enabled, and have authorised this host.

## USB mode

1. Connect the phone using a data-capable USB cable.
2. Enable USB debugging and accept the Android authorisation prompt.
3. In Penrose Connectivity, refresh discovery and verify the device is authorised.
4. Open `/screen-mirror`, choose **USB cable (ADB)**, refresh the device list,
   select the phone and start mirroring.

## Wireless mode

1. Enable Developer options and Wireless Debugging on the phone.
2. Pair the phone with this host using the existing Penrose Connectivity pairing
   workflow. Keep the pairing code private.
3. Connect the resulting ADB-over-Wi-Fi endpoint and verify it appears as an
   authorised `wifi_adb` device.
4. Open `/screen-mirror`, choose **Wireless Debugging / Wi-Fi ADB**, refresh,
   select the phone and start mirroring.

## Privacy and limitations

- Obtain the customer's informed permission before viewing or controlling a
  device. Mouse/keyboard control is opt-in and disabled by default.
- Penrose launches a native scrcpy desktop window on the API host. The screen
  is not relayed into the browser or to a remote cloud service.
- Audio forwarding is disabled and Penrose does not record the screen.
- A phone that is fully unpowered, cannot boot Android, or cannot establish an
  authorised ADB session cannot be mirrored. This does not prevent separate
  evidence-led dead-phone assessment.
- The feature does not bypass screen locks, account protection, MDM or ownership
  controls. It does not issue shell commands, reboot, flash or modify partitions.
- The server accepts only a device identifier from its latest authorised
  discovery inventory and constructs a fixed scrcpy argument list. Arbitrary
  executable arguments are not accepted.
- The current implementation manages one mirror session per Penrose process.
