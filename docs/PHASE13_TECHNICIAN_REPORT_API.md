# Phase 13 — Technician Report API

Phase 13 exposes the consolidated Phase 12 technician diagnostic report through
the local JSON API.

## Endpoint

`GET /api/connectivity/report`

The caller must have the existing `diagnostics.view` permission. The response
contains the report summary, evidence-backed findings, manufacturer guidance,
transport reconciliation, device-history metadata, manual recommendations,
limitations and safety boundaries.

## Evidence and safety

- Uses only evidence already collected by the connectivity workspace.
- Does not start discovery, run ADB/USB commands, probe a network, pair or
  connect to a device, or modify device or driver state.
- Does not include raw serial numbers, IP addresses or pairing credentials.
- Empty evidence is reported as insufficient evidence; it is not converted
  into a confirmed hardware fault.
- Existing connectivity RBAC and audit recording apply.

Example:

```powershell
Invoke-RestMethod -Uri "http://127.0.0.1:8765/api/connectivity/report" -Headers @{ Authorization = "Bearer <session-token>" }
```

The API listens on the configured local address and port; use the actual
configured port for the running instance.
