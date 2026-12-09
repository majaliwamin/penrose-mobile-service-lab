# Phase 22 — Dead-phone and unresponsive-device assessment

## Purpose

Introduce an evidence-gated workflow for phones that are switched off,
unresponsive, not booting, or unable to enumerate over USB. A damaged or
disconnected charging port must not prevent a technician from continuing with
a separate, qualified board-level assessment.

## Starter-pack review

The supplied `phone_detector.py` provides three detection channels:
ADB, Fastboot and raw USB. It includes USB identifiers for selected Qualcomm,
MediaTek, Apple, Samsung, Unisoc and HiSilicon modes, plus connection lifecycle
events. It is a useful detector foundation, but it does not measure battery
voltage, board current, resistance, power rails or component health. Its USB
identifier table must be verified against actual devices and driver behaviour
before production use.

## Implemented foundation

- A structured dead-phone intake accepts the reported symptom and exact device
  identity when known.
- Damaged/disconnected charging ports are explicitly represented as an
  unavailable USB path, not as a dead motherboard.
- Real measurement observations can be recorded with metric, unit, source and
  evidence reference.
- Bench-supply observations are rejected unless the caller confirms a qualified
  technician, manufacturer-specific procedure, verified polarity and verified
  current limit.
- No universal voltage/current/resistance threshold is used to diagnose a
  component. Measurements must be compared with authoritative documentation
  for the exact model and board revision.
- The initial conclusion remains `not_confirmed`; this phase does not declare
  a PMIC, charging IC, CPU, RAM, storage or motherboard failure.

## Supported measurement fields

| Metric | Unit |
|---|---|
| Battery voltage | V |
| USB input voltage | V |
| USB input current | A |
| Bench supply voltage | V |
| Bench supply current | A |
| Resistance to ground | ohm |

Every reading requires a real instrument or technician source and an evidence
reference. Missing data remains missing; no reading is generated.

## Safety boundaries

This phase records and structures evidence. It does not instruct customers to
open a phone, does not power or probe a board, does not execute arbitrary USB
commands, and does not modify device firmware or partitions. Physical
measurements are for qualified technicians following manufacturer-specific
service documentation and appropriate ESD/electrical precautions.

## API integration

The authenticated loopback API exposes \`POST /api/diagnostics/dead-phone-assessment\`
under the existing \`diagnostics.view\` permission. Submit the assessment object
as the request body (or under an \`assessment\` property). Invalid metrics,
units, provenance or bench-supply safety confirmations are rejected with HTTP
400. The endpoint returns a structured assessment response; it does not persist
a diagnostic session or claim a physical test has been performed.

A read-only `GET /api/diagnostics/dead-phone-usb-scan` endpoint now reuses the
existing connectivity workspace's ADB and Fastboot enumeration under
`diagnostics.view`. Its response explicitly identifies the scan scope, states
that raw USB boot modes are not scanned by this endpoint, and confirms that no
device power or state is changed. A missing enumeration is returned as limited
evidence, never as a dead-board diagnosis.

A permission-gated `GET /api/diagnostics/dead-phone-raw-usb-scan` route now
uses the new read-only PyUSB enumerator for the starter-pack's allowlisted
VID/PID modes: Qualcomm EDL/diagnostic, MediaTek BROM/Preloader, Apple DFU/
Recovery/normal-mode range, Samsung Download, Unisoc/Spreadtrum and HiSilicon.
It reads USB descriptor identifiers only; it does not read serial strings,
claim interfaces, detach drivers, send USB transfers or flash devices. The
result labels identity confidence as mode-only: VID/PID does not establish
the exact phone model or PCB revision. PyUSB is optional and is included in
the existing `instruments` extra (`pip install .[instruments]`). A missing
backend and an empty scan are reported separately.

A technician-initiated `POST /api/diagnostics/dead-phone-detection` route
also runs the existing audited connectivity refresh and returns the current
ADB/Fastboot device snapshot, scan errors and explicit limitations. It is
permission-gated by the existing diagnostics/connectivity controls. This is a
fresh read-only scan, not a power-on test; it cannot see a phone whose USB
interface never enumerates.

The browser workflow, persistent dead-phone assessment history, validated live
instrument protocols and automatic raw-USB monitoring are not yet integrated.
The supplied starter-pack's raw USB detector is not yet connected to this route.
Those remain subsequent tasks and must not be represented as active capabilities
until implemented and physically validated.
