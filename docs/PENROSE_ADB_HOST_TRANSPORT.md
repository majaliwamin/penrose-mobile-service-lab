# Penrose ADB host transport — implementation boundary

The first Penrose-owned host transport increment is `app/services/connectivity/adb_transport.py`.

## Implemented
- ADB packet header encoding/decoding (little-endian command, arguments, payload length, checksum and command magic).
- Bounded packet sizes and exact-read handling.
- TCP connection negotiation using `CNXN`.
- ADB token authentication through injected signing and optional public-key callbacks.
- Fail-closed behaviour when the Android device has not authorised the Penrose host key.
- No subprocess invocation and no dependency on the standalone `adb` executable.

## Not yet implemented
- USB bulk endpoint discovery and transport (including Windows WinUSB/libusb driver handling).
- Android wireless-debugging TLS pairing and secure connection (distinct from legacy TCP ADB).
- ADB multiplexed `OPEN/OKAY/WRTE/CLSE` streams.
- Launching the imported Penrose Android capture server over an authenticated ADB shell stream.
- Video decoder, WebRTC relay and browser rendering.

The TCP transport is a protocol foundation, not a complete ADB client and not yet connected to the mirroring session lifecycle. It must not be described as live mirroring.
