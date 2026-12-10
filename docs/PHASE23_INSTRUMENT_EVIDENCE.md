# Phase 23 — Instrument evidence and electrical intelligence foundation

## Scope

Phase 23 begins the instrument integration work by introducing a common,
validated evidence record and a conservative reference-comparison contract.
It builds on the existing optional PySerial, PyUSB, HIDAPI and PyVISA
enumeration adapters. It does **not** claim that a physical instrument is
connected, calibrated, protocol-compatible or physically validated.

## Evidence record

Each observation records:
- metric and exact unit;
- numeric value without synthetic defaults;
- source type (validated instrument protocol or technician-entered observation);
- instrument/source identifier and protocol status;
- timezone-aware observation timestamp and operator;
- evidence reference;
- manufacturer, exact model and independently verified physical PCB revision;
- calibration state, optional due date and measurement uncertainty;
- test conditions and optional notes.

An instrument-sourced reading is rejected unless its read protocol is marked
`validated`. A technician-entered value is kept explicitly separate from a
machine-acquired reading. Unknown calibration remains unknown; it is never
silently promoted to current.

## Supported metric vocabulary

The initial vocabulary covers voltage, current, resistance, diode drop,
temperature and frequency, with explicit units. It does not impose universal
electrical limits or infer component health.

## Reference comparison

A comparison is available only when manufacturer, exact model, independently
verified physical board revision, metric, unit and test conditions match.
The reference must carry a source and reference identifier. The output is
arithmetic (difference and, where defined, percentage difference) only.
There is no pass/fail judgement, automatic fault declaration or extrapolation
between board revisions.

## Safety and limitations

- No hardware is powered, probed, programmed or modified by this module.
- No device protocol is invented or enabled by this phase.
- Existing adapters still report protocol support as unsupported until a
  device-specific protocol is implemented and validated.
- Calibration and uncertainty metadata are provenance, not proof of accuracy.
- A matching reference must itself be authoritative and independently
  reviewed before use in a technician workflow.
- Physical validation against actual supported instruments remains pending.

## Tests

Automated tests cover numeric validity, units/provenance, protocol gating,
timezone requirements, board-revision matching and reference-condition
matching. Hardware-in-the-loop validation is not claimed.


## Persistent workshop workspace

The instrument workspace adds two persistent records:

- `diagnostic_instruments`: workshop asset registry, with registered/retired
  lifecycle, manufacturer/model, adapter kind, protocol state and calibration
  metadata. Registration is not proof of physical connection.
- `instrument_measurements`: immutable measurement snapshots linked to a
  registered instrument and optionally to a diagnostic session and/or repair
  record. The full validated evidence payload is retained with the record.

### API

- `GET /api/diagnostics/instrument-registry` — list registered assets.
- `POST /api/diagnostics/instrument-registry` — register a workshop instrument.
- `POST /api/diagnostics/instrument-registry/{id}/retire` — retire an asset.
- `GET /api/diagnostics/instrument-measurements` — retrieve measurement history,
  filterable by instrument, diagnostic session, repair record or metric.
- `POST /api/diagnostics/instrument-measurement` — persist a validated
  measurement against a registered asset and case/session.

Read access requires the diagnostics view permission; write access requires
the diagnostics run permission. Measurement creation requires an existing
registered, non-retired instrument and an existing diagnostic session or
repair record. The evidence source identifier must exactly match the registered
instrument identifier. Machine-acquired readings additionally require the
protocol to be marked validated in both the registry and evidence payload.

### Data integrity

Duplicate evidence identifiers are rejected. Records preserve the original
observation timestamp and separately record when Penrose stored the evidence.
Measurements are append-only through this API; corrections should be captured
as a new evidence item rather than silently rewriting a prior observation.
The registry supports retirement rather than deletion so historical evidence
remains attributable.

The initial implementation records provenance and history only. It does not
open hardware connections, acquire measurements, attest calibration, or
automatically diagnose faults.

Protocol validation cannot be self-attested through the registration API.
Newly registered instruments default to unsupported protocol status; a future
adapter implementation must be reviewed and validated before instrument-
acquired readings can be accepted. Technicians can still record clearly labelled
manual observations against registered workshop assets.

### Technician interface

The main workspace navigation exposes `Instrument Lab`, served at
`/instrument-lab`. The page supports asset registration, technician-entered
measurement capture and history review. It reuses the existing same-origin
Penrose session token and calls the permission-protected APIs. It does not
attempt device discovery or instrument I/O.

### PCB revision trust boundary

A revision entered without an approved PCB verification record is stored as
`technician_reported`; it is not eligible for reference comparison. To record
an independently verified revision, the measurement must reference an existing
PCB verification record with status `approved`, and its manufacturer, exact
model and board revision must match. Pending, rejected, missing or mismatched
records are refused. The existing independent-review workflow remains the
authority; the Instrument Lab cannot approve its own PCB evidence.
