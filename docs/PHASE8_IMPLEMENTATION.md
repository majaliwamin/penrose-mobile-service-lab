# Phase 8 — Evidence-Based Android Hardware Diagnostics

## Scope and safety boundary

Phase 8 adds modular Android hardware diagnostics, fault correlation, technician
observations, repair-record association and HTML/PDF reporting to the existing
service lab. It extends Phases 1–7 in place; it does not create a parallel
project and does not alter the firmware repository, compatibility engine,
importer, Phase 6 diagnostics, adapters, database schema history or reports.

This phase does **not** implement, revisit or infer FRP, screen-lock, bootloader
or account bypass analysis.

All device-facing operations are read-only. The diagnostic command layer uses a
strict ADB/Fastboot allowlist checked before any process starts. Rejected
operations include reboot, bootloader reboot, flash, erase, format, wipe,
factory reset, unlock/lock, `setprop`, `put`, package install/uninstall, `push`,
`pull`, `su`, `am`, `input`, `screencap`, `screenrecord`, shell redirection and
paths outside the small list of safe `/proc`/`/sys` reads. No destructive storage
test, bad-block scan, partition write, factory reset or device modification is
performed.

Missing, unsupported or failed observations are stored explicitly with a reason.
Nothing is fabricated, and no heuristic finding is presented as a confirmed
hardware failure.

## Components

| Path | Responsibility |
| --- | --- |
| `app/services/diagnostics/models.py` | Evidence, test, finding, device, log and session contracts |
| `app/services/diagnostics/config.py` | Conservative configurable thresholds and module catalogue |
| `app/services/diagnostics/redaction.py` | Redaction, identifier masking and bounded snippets |
| `app/services/diagnostics/utils.py` | Small parsing helpers shared by modules |
| `app/services/diagnostics/adapters.py` | Read-only ADB/Fastboot allowlist and safe command runner |
| `app/services/diagnostics/device_identification.py` | Per-field device provenance, ADB and Fastboot modes |
| `app/services/diagnostics/battery_diagnostics.py` | Android-reported battery state; no capacity/health percentage claim |
| `app/services/diagnostics/storage_diagnostics.py` | Usage, mount state and reported error indicators |
| `app/services/diagnostics/cpu_performance_diagnostics.py` | Cores, cumulative CPU use, memory and process summary |
| `app/services/diagnostics/thermal_diagnostics.py` | Reported thermal indicators and temperatures |
| `app/services/diagnostics/connectivity_diagnostics.py` | Interface state without private communications or location history |
| `app/services/diagnostics/display_touch_diagnostics.py` | Guided display/touch checks requiring technician observation |
| `app/services/diagnostics/audio_diagnostics.py` | Consent-gated audio guidance; no recording by default |
| `app/services/diagnostics/camera_diagnostics.py` | Feature detection and guided checks; no image capture |
| `app/services/diagnostics/sensor_diagnostics.py` | Sensor presence and guided functional checks |
| `app/services/diagnostics/log_intelligence.py` | Redacted, bounded log classification and repetition grouping |
| `app/services/diagnostics/rules.json` | Declarative advisory fault-correlation rules |
| `app/services/diagnostics/fault_correlation.py` | Rule evaluation and evidence-backed finding construction |
| `app/services/diagnostics/instruments.py` | Optional external instrument interfaces and explicit unavailability |
| `app/services/diagnostics/reporting.py` | Standalone HTML and dependency-free PDF writers |
| `app/services/diagnostics/service.py` | Shared orchestration, persistence, history and export facade |
| `app/models/diagnostics.py` | Additive SQLite models for sessions, findings, observations and reports |
| `alembic/versions/002_phase8_diagnostics.py` | Additive Phase 8 migration |
| `app/api/server.py` | Loopback JSON API routes for diagnostic sessions and reports |
| `app/api/static/index.html` | Browser Hardware Diagnostics tab |
| `app/ui/main_window.py` | Desktop Hardware Diagnostics tab with background worker |
| `tests/test_phase8_diagnostics.py` | Synthetic-log and mocked-adapter test suite |

## Evidence contract

Every observation carries:

- a stable field name and value (or `null` when unavailable);
- a status such as `detected`, `manual`, `inferred`, `instrument`,
  `unavailable`, `unsupported` or `error`;
- a source and evidence reference;
- confidence;
- a reason when the value is not directly observed.

Every test records instructions, limitations, recommended inspection steps,
required tools and a physical-inspection flag. Every finding includes observed
evidence, more than one possible cause, confidence and rationale, recommended
steps, required tools, physical-inspection flag and limitations. Rule findings
always state that they are advisory and not a confirmed hardware failure.

## Modules

The catalogue exposed by `GET /api/diagnostics/modules` is:

- device identification and provenance;
- battery;
- storage;
- CPU and performance;
- thermal;
- connectivity;
- display and touch (guided);
- audio (guided, consent-gated);
- camera (guided);
- sensors;
- system log intelligence.

Fastboot-only devices receive explicit unsupported results for modules that
require ADB. Guided modules produce `manual` observations, not simulated
pass/fail measurements. Audio recording is unavailable unless the caller
provides explicit consent; even then, no recording is stored by this release.

## Privacy and redaction

Redaction is applied before persistence and before display. It covers email
addresses, phone-number-like sequences, bearer tokens, cookies, passwords, API
keys, account/IMSI/ICCID/IMEI identifiers, coordinate pairs, message bodies,
MAC addresses and URL query values. Only bounded redacted log summaries are
retained; raw log lines are discarded. Serial numbers are masked with a stable
correlation suffix and digest. Personal messages, credentials, location history
and media are not collected.

Technician observations are redacted on write. Reports include a privacy note
listing the applied rules.

## Correlation rules

`rules.json` is data, not Python code. It can be replaced with an explicit path
or through `PENROSE_DIAGNOSTICS_RULES`. Conditions support direct evidence
comparison, test-status checks, log-category counts, repeated-event counts and
configurable thresholds. Thresholds can be supplied through
`PENROSE_DIAG_<NAME>` environment variables or stored through
`POST /api/diagnostics/settings`. Rules only add advisory findings; they never
change raw evidence or assert a confirmed component failure.

## External instruments

PySerial, PyUSB, HIDAPI and PyVISA drivers are optional extras
(`python -m pip install -e ".[instruments]"`). Discovery reports real identified
interfaces only. If a driver is absent or a protocol is not configured, the
result is `unsupported`/`error` with a reason. No fake current, voltage,
temperature or thermal-image reading is produced.

## Persistence

The additive migration creates `repair_records`, `diagnostic_sessions`,
`diagnostic_results`, `diagnostic_findings`, `technician_observations`,
`report_artifacts` and `diagnostic_settings`. It checks for existing tables
before creating them, so `alembic upgrade head` is safe on an existing Phase 6/7
database and preserves prior records. `init_db()` also registers the new models
for fresh databases.

Sessions retain the masked device identifier, connection mode, modules, status,
cancellation reason and a JSON result snapshot. Individual tests, findings,
observations and report artifacts are separately queryable. HTML and PDF
artifacts are written under `%LOCALAPPDATA%\Penrose\MobileServiceLab\diagnostic_reports`
(or under `PENROSE_DATA_DIR`) with a SHA-256 checksum recorded in the database.

## Local JSON API

In addition to the Phase 7 endpoints, the loopback API exposes:

- `GET /api/diagnostics/devices` — enumerated devices and tool capabilities;
- `GET /api/diagnostics/modules` — module catalogue;
- `GET /api/diagnostics/settings` — active thresholds;
- `POST /api/diagnostics/settings` — update allowlisted thresholds;
- `GET /api/diagnostics/instruments` — instrument discovery states;
- `GET /api/diagnostics/sessions` — session history;
- `GET /api/diagnostics/session/{id}` — full session detail;
- `POST /api/diagnostics/session` — run a non-destructive suite;
- `POST /api/diagnostics/cancel` — request safe cancellation after the current step;
- `POST /api/diagnostics/session/{id}/observation` — add a redacted note;
- `GET /api/diagnostics/repair-records` — repair records;
- `POST /api/diagnostics/repair-record` — create a repair record;
- `POST /api/diagnostics/session/{id}/link` — associate a repair record;
- `POST /api/diagnostics/report` — export `html` or `pdf`;
- `GET /api/diagnostics/reports` and `GET /api/diagnostics/report/{id}` — artifacts.

A POST body for a session may include `serial`, `modules`, `repair_record_id`,
`observations`, `audio_consent`, `audio_consent_reference`, `include_logs` and
`cancel_token`. Omitting `serial` uses the first enumerated device; when no
device is connected the suite records explicit `unsupported` tests.

## User interfaces

The browser UI adds a dark **Hardware Diagnostics** tab with safety banner,
device/module selection, explicit cancellation, progress, test table, findings,
instrument state, history, observations, repair-record association and report
export. The desktop PySide6 window adds a **Hardware Diagnostics** tab with a
`QThread` worker so collection never blocks the UI thread; cancellation is
checked between read-only steps.

Changing API or UI code requires restarting the local server and any open
desktop application.

## Tests and validation

```powershell
python -m pytest -q
ruff check .
python -m compileall -q app alembic tests tools
alembic upgrade head
```

The Phase 8 suite uses mocked adapters and synthetic logs; no physical phone is
required. It covers the destructive-command allowlist, device provenance in ADB
and Fastboot modes, threshold parsing without capacity claims, storage/CPU/
thermal/sensor results, log classification and redaction, rule contracts and
thresholds, no-device states, instrument unavailability, persistence,
observations, repair linkage, HTML/PDF export and the full API workflow.

## Known limitations

- pySerial, PyUSB, HIDAPI and PyVISA are not installed in the validation
  environment; instrument discovery therefore reports explicit unsupported
  states and no protocol driver reads real instrument values.
- PySide6 is optional and was not installed in the validation environment;
  the desktop tab is syntax-compiled and import-tested only when available.
- Guided display, touch, camera, sensor and audio checks need a technician;
  they are not automated pass/fail assertions.
- Battery state-of-health percentage, actual capacity and internal resistance
  are not inferred from Android-reported values.
- The PDF writer emits a text-only, dependency-free PDF; it is intended for
  service evidence, not typeset printing.
- External instrument protocols are interfaces only. A specific meter must be
  identified and a validated driver configured before readings can exist.
