# Phase 12 — consolidated technician diagnostic report

## Purpose

Provide one evidence-led report that combines the existing connectivity observations,
USB/ADB failure classification, manufacturer guidance, transport reconciliation and
device observation history.

## Interface

`ConnectivityWorkspaceService.technician_report(identity, usb_diagnosis=None)`

The caller may pass the result of the existing, separately permission-gated
`usb_diagnostics` operation. If omitted, the report uses only the current device
snapshot and history. The report builder itself is deterministic and side-effect free.

## Report contents

- Summary counts and overall assessment.
- Redacted device references, transport, state, freshness and identification provenance.
- Findings with severity, evidence, confidence, possible causes and limitations.
- Deduplicated, manual and non-destructive recommendations.
- OEM manual checks when manufacturer evidence is available.
- Exact-identifier transport reconciliation policy and persistent-history metadata.
- Collection warnings and explicit safety limitations.

## Safety boundaries

- Requires the existing `diagnostics.view` permission.
- Does not run discovery, ADB, Fastboot, PowerShell, network probes or device-shell commands.
- Does not pair, connect, disconnect, modify drivers, reboot, flash, unlock or mutate devices.
- Never includes raw serials, raw IP endpoints or pairing credentials.
- Stale observations are not treated as proof of disconnection.
- Possible causes are advisory; no report finding claims a confirmed hardware fault.

## Validation

The Phase 12 tests cover report composition, severity normalization, recommendation
deduplication, identifier redaction, stale-observation caveats, insufficient evidence,
and the service-level no-command boundary.
