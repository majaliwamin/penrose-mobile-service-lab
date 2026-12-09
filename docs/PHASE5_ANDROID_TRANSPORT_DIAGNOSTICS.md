# Phase 5 — Android USB and ADB Transport Diagnostics

Phase 5 adds a deterministic, read-only analysis layer over the existing sanitised USB, Windows Plug-and-Play, ADB, Fastboot and toolchain snapshots.

## What it diagnoses
- ADB missing from the host toolchain.
- ADB unauthorized, offline, permission-denied and ready states.
- Windows PnP seeing a phone while ADB does not.
- MTP visibility without an ADB interface.
- No Windows/ADB USB evidence.
- Fastboot-only visibility and missing Fastboot tooling.

## API
- `GET /api/connectivity/analysis` — returns findings, evidence summaries and recommended non-destructive checks.

## Safety and limitations
- The analysis reuses existing read-only scan outputs; it does not execute new device commands.
- It does not install, update or remove drivers, pair devices, reboot, connect, flash, unlock or modify devices.
- Findings are hypotheses. A Windows PnP status of `OK` is not a complete Device Manager problem-code report.
- Physical-device validation on Windows remains necessary for OEM-specific driver behaviour.
