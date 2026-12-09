# Phase 15 — Live Wi-Fi ADB device monitoring

## Scope

Phase 15 adds an explicit, opt-in live monitoring control to the Connectivity workspace. It reuses the existing audited `POST /api/connectivity/refresh` operation and the existing ADB device-list parser. It does not add another ADB process manager or change pairing semantics.

## Behaviour

- A technician with `diagnostics.run` permission selects **Start live monitoring**.
- The UI performs an immediate read-only ADB/Fastboot device refresh, then repeats every 12 seconds while the Connectivity tab is active and the browser document is visible.
- Twelve seconds is deliberately slower than the configured default limit of eight discovery attempts per minute.
- Leaving the Connectivity tab or hiding the browser suspends polling. Returning to the visible Connectivity tab resumes polling only if the technician previously enabled it.
- **Stop live monitoring** clears the timer immediately. Monitoring is not enabled automatically on application startup.
- The monitor refreshes transport/device state only. It does not repeatedly scan mDNS, pair, connect, disconnect, enable TCP/IP, run shell commands, or modify the handset.
- Pairing codes remain transient and are not used by the monitor.

## State interpretation

ADB `device` rows are reported as authorized/live at the time of the latest successful device-list scan. A failed scan must not be interpreted as a confirmed disconnect; the existing connectivity snapshot logic retains last-known observations and marks them stale. mDNS advertisements remain discovery evidence, not proof of a live ADB session.

ADB may list the same handset under both an IP endpoint and an mDNS TLS endpoint. These are distinct transport identifiers; the UI preserves both observations rather than guessing identity or silently merging them.

## Verification

The Phase 15 UI regression test checks that monitoring is opt-in, permission-gated, visibility-aware, uses the existing refresh API, and does not introduce automatic pairing or connection behaviour. Real-device confirmation still requires running the updated application on the technician's Windows PC while the Android phone is connected.
