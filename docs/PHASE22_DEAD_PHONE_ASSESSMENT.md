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
under the `diagnostics.run` route gate and the additional `diagnostics.view` assessment check (both permissions are required). Submit the assessment object
as the request body (or under an \`assessment\` property). Invalid metrics,
units, provenance or bench-supply safety confirmations are rejected with HTTP
400. The endpoint returns a structured assessment response; it does not persist
a diagnostic session or claim a physical test has been performed.

A read-only `GET /api/diagnostics/dead-phone-usb-scan` endpoint reuses the
existing connectivity workspace's ADB and Fastboot enumeration. A separate
`GET /api/diagnostics/dead-phone-raw-usb-scan` endpoint enumerates allowlisted
raw USB VID/PID modes. The combined technician-initiated
`POST /api/diagnostics/dead-phone-detection` runs the existing ADB/Fastboot
refresh and the raw USB scan in one request. A missing enumeration is returned
as limited evidence, never as a dead-board diagnosis. The assessment response
leaves `usb_path_available` as `null` and marks it
`not_independently_verified` until discovery evidence is explicitly associated
with the case; the reported symptom alone does not establish USB availability.

The permission-gated `GET /api/diagnostics/dead-phone-raw-usb-scan` route
uses the new read-only PyUSB enumerator for the starter-pack's allowlisted
VID/PID modes: Qualcomm EDL/diagnostic, MediaTek BROM/Preloader, Apple DFU/
Recovery/normal-mode range, Samsung Download, Unisoc/Spreadtrum and HiSilicon.
It reads USB descriptor identifiers only; it does not read serial strings,
claim interfaces, detach drivers, send USB transfers or flash devices. The
result labels identity confidence as mode-only: VID/PID does not establish
the exact phone model or PCB revision. PyUSB is optional and is included in
the existing `instruments` extra (`pip install .[instruments]`). A missing
backend and an empty scan are reported separately.

The combined detection route returns ADB/Fastboot endpoints alongside raw USB
mode observations, scan errors and explicit limitations. It is a fresh
read-only scan, not a power-on test; it cannot see a phone whose USB interface
never enumerates.

## Phase 22.3 browser laboratory workspace

The authenticated technician workspace is served at `/dead-phone` on the same
origin as the Penrose application. It reuses the existing browser session token
from `sessionStorage` and submits requests to the existing permission-gated
assessment and detection APIs.

The workspace provides:
- Device intake for manufacturer, model, independently verified physical PCB
  revision and reported symptom.
- Explicit technician-triggered ADB/Fastboot/raw USB discovery, with the
  backend's scan status, errors, limitations and interpretation shown as
  returned.
- Manual capture of supported voltage, current and resistance observations,
  with exact units, source and evidence reference.
- Bench-supply safety confirmations; the assessment API rejects missing
  confirmations or missing bench-supply readings.
- Structured display of the conservative assessment response and next steps.

The workspace does not create simulated readings, claim live instrument
integration, infer a component fault, or persist a case history. Navigation to
the workspace uses a native same-origin link. Automated tests also cover the
unknown USB-availability state and each individual bench-supply safety gate. It is a
same-origin browser interface; an active Penrose session with the required
diagnostic permissions is needed. The interface does not provide photo upload
or board-image localisation in this phase.

Persistent dead-phone assessment history, validated live instrument protocols
and continuous connect/disconnect monitoring remain future work. The raw USB
mode table and scanner have automated mocked coverage, but have not yet been
validated against physical phones or every supported host USB backend.
