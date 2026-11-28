# Release-candidate hardening: hardware, signing, packaging and maintenance

This document closes the remaining release gaps in the existing Phase 1–14
workspace. It is additive: no earlier workflow is replaced, and the application
never commits, tags, pushes or signs anything automatically. Git publishing is a
separate explicit operator action.

## Version and build identity

The application version, package version, API response, readiness report and RC
manifests now resolve consistently to **`0.11.0-rc1`**. `build_identity()` also
records `build_id` (`PENROSE_BUILD_ID` or `local-source`) and commit metadata. A
commit hash is reported only when a local Git checkout can answer
`git rev-parse --short HEAD`; otherwise the value is `unavailable` with a reason.
No network lookup and no automatic commit/tag/push is performed.

## Android hardware validation plan

Select the `android_hardware` template in **Pilot & Release**, or call
`POST /api/pilot/plans` with `"template": "android_hardware"`, then start a run.
The service creates one not-run item for each required case type:

| Case type | Windows evidence the technician must record |
| --- | --- |
| `usb_adb` | Redacted `adb devices -l` output from one real Android device over USB |
| `usb_fastboot` | Redacted `fastboot devices` output, with no flashing or partition write |
| `usb_matrix` | At least two cables and two ports or a powered hub, with labels and enumeration results |
| `wifi_adb` | Same-network or MiFi connect/disconnect evidence from the existing connectivity panel |
| `wireless_pairing` | Android 11+ wireless-debugging pairing reviewed; the six-digit code is never stored |
| `bluetooth` | Adapter presence and manual metadata, while the transport remains `unsupported` |
| `instruments` | Optional adapter/driver status and whether a real bench instrument is present |
| `scope_safety` | Scope/environment, limitations, evidence reference and safety boundary |

Use **Load hardware instructions** in the UI or `GET /api/pilot/capabilities` to
show the same Windows steps. Every hardware result now records `status`, `actor`,
timestamp, `environment` (scope), `evidence_ref`, `observed`, `reason` and
`limitations`. Non-pass hardware results require a reason, and
all hardware results require a scope/environment object. IMEIs, serials,
pairing codes and raw device output are not stored.

The `hardware_pilot` readiness gate can pass only when all eight required case
types have recorded, non-`not_run` evidence. Missing evidence stays `not_run`;
`unavailable` evidence stays `unavailable`; failures and blockers remain
failures and blockers. A partial checklist can never become a pass.

## Optional external manifest signing

The local Phase 11/14 SHA-256 hash chains remain the default integrity control.
`ManifestSigningService` adds an optional HMAC-SHA256 layer:

- Default and current state: `unsigned_local_hash_chain`.
- Configure by setting `PENROSE_RELEASE_HMAC_KEY` (or point
  `PENROSE_RELEASE_HMAC_ENV` at another uppercase variable name).
- The key value is read from the environment at call time. It is never stored in
  SQLite, logs, API responses, audit events, exports or the artifact checklist.
  Only the variable name appears as `key_ref`; displayed values are `[MASKED]`.
- Signatures cover a canonical payload of format, label, version, schema,
  checksum and artifact digests. `GET /api/pilot/signature` shows masked status.
- `POST /api/pilot/packages/{id}/verify` recomputes the manifest checksum and
  artifact digests, verifies the signature when configured, and audits
  `release.manifest_signed`, `release.signature_verified` or
  `release.signature_failed` as applicable.

No external signing key or certificate is configured in this environment, so no
externally signed signature is claimed.

## Optional desktop startup

`python -m app.main --check` reports version and PySide6 availability without
opening a window. `python -m app.main --version` prints only the version. If
PySide6 is missing, the launcher exits with code `3` and the actionable message
to install `PySide6` or the `ui` extra; the browser UI and headless services still
work. Install with:

```powershell
python -m pip install PySide6
# or
python -m pip install -e ".[ui]"
```

## Optional instrument adapters

`GET /api/diagnostics/instrument-capabilities` reports adapter-level
`driver_status`, `protocol_status` and `physical_validation`. Missing drivers
are `unavailable`; installed drivers can enumerate devices but still report
`protocol_status: unsupported` and `physical_validation: not_run`. No reading is
simulated. Driver failures are caught and reported as `error` rather than
silently hidden. `InstrumentManager([])` now honestly means no adapters, not the
default set.

## Packaging and code-signing hook

`scripts/build_package.ps1` runs local checks, creates a wheel when `pip wheel`
is available, and calls `tools/build_release_artifacts.py`. The checklist is
version-stamped and contains SHA-256 digests, build/commit metadata, manifest
signing status and code-signing status.

Code signing is **not configured** unless a local administrator sets
`PENROSE_CODE_SIGN_COMMAND` to a trusted signing command and passes `-Sign` (or
`--sign` to the Python tool). `PENROSE_CODE_SIGN_CERT_REF` may name a certificate
reference, but certificate bytes and command values are never stored. The hook
is opt-in and emits only `not_configured`, `configured_not_applied`, `applied` or
`failed`; no code-signed artifact is claimed without actually running the hook.

## In-process maintenance and retention

`app/services/maintenance/` adds admin-only, RBAC-gated jobs
(`maintenance.view`, `maintenance.run`). Every create/enable/disable/run event is
appended to the Phase 11 hash chain with an actor, role and redacted outcome.
Jobs are limited to file retention in allowlisted directories under the local
data directory: `release_packages`, `logs` and `support_bundles`. Live database
records and device data are never deleted.

The scheduler is **in-process only**. It starts when `python -m app.api.server`
starts and stops when that process exits. It does not register with Windows Task
Scheduler, does not run as a Windows service and does not run while the app is
closed. Per-job locks prevent concurrent runs and record `skipped` when a second
run is attempted. Dry-run is the default; `preview` lists candidates without
deleting them. `run` with `"dry_run": false` applies deletion. Failures are
recorded with redacted error text. `GET /api/maintenance` reports scheduler
state, jobs and history.

## Continuous integration

`.github/workflows/ci.yml` runs on pushes to `main` and on pull requests. It
installs the `test` extra, then checks Ruff, `compileall`, Alembic
`upgrade head → downgrade 005_phase11 → upgrade head`, the full pytest suite, a
wheel build and the artifact checksum tool. CI reports signing status only; it
never supplies a key, certificate or signing command and never pushes changes.

## Verification

```powershell
python -m pytest -q
python -m ruff check .
python -m compileall -q app alembic tests tools
python -m alembic upgrade head
python -m alembic current
python -m app.main --check
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_package.ps1
```

The browser UI JavaScript can be extracted and checked with `node --check`.

## Honest limitations

- Hardware has **not been physically validated** in this environment: no real
  Android device, Wi-Fi ADB target, Bluetooth adapter or cable/port/hub matrix
  was exercised. All hardware-dependent evidence remains `not_run` or
  `unavailable` with reasons.
- Optional instrument drivers and hardware have **not been physically
  validated**. PySerial, PyUSB, HIDAPI and PyVISA are detected only when
  installed; no real bench instrument reading was performed.
- No external signing key or certificate is configured, so external manifest
  signing is `unsigned_local_hash_chain` and code signing is `not_configured`.
- No OS-level scheduler was implemented or tested. Maintenance runs only while
  the app process is running.
- PySide6 `6.12.0` was installed and `--check` reported it available. The GUI
  launch was a bounded process-start check, not an interactive functional test.
