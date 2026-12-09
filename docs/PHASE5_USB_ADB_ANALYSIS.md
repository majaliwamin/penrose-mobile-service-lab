# Phase 5 — USB/ADB connection failure analysis

Phase 5 adds a deterministic evidence classifier to the existing USB detection
report. It does not replace the existing USB, ADB, Fastboot or Windows PnP
probes and does not add any device-side command.

## Diagnoses

The classifier distinguishes:
- no phone visible to Windows PnP or ADB;
- phone visible to Windows but no ADB endpoint;
- MTP/portable-device visibility without an ADB interface;
- ADB authorization pending;
- ADB endpoint offline;
- host USB permission denied;
- Windows PnP device error;
- Fastboot-only visibility;
- ADB tool/server error;
- authorized ADB ready.

Each diagnosis includes a stable code, severity, concise explanation, evidence
summary and ordered manual next steps. The analyzer consumes only the already
collected report; it does not run commands, query the phone, install/change
drivers, pair, connect, reboot or modify device state.

## Boundaries and limitations

- Windows PnP status is a host observation, not a complete driver diagnosis.
  Device Manager remains the authoritative source for a Windows problem code.
- MTP visibility is only a clue that the phone's portable-device interface is
  present; it does not prove that USB debugging or an OEM ADB interface exists.
- The classifier does not claim to identify cable quality, a damaged port, or
  a specific driver package from insufficient evidence.
- Automated tests use synthetic reports. Real Samsung M13 USB and Wi-Fi ADB
  validation remains a separate hardware test.
