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
