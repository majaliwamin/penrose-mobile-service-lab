# Phase 14 — pilot validation, feedback incorporation and release-candidate readiness

Phase 14 adds an integrated **Pilot & Release** workspace to the existing local
browser UI. It composes Phase 11 RBAC/audit/backup/preflight, Phase 12 dashboard
readiness, Phase 13 connectivity evidence and Phase 10 case feedback. It does
not replace or weaken any earlier phase.

## Safety and privacy boundary

- Android only; iPhone remains deferred.
- No device modification, flashing, destructive command, partition write or
  bootloader/FRP/MDM/ownership bypass.
- No IMEI tracking, carrier/network location lookup, surveillance or stealth tracking.
- No external telemetry. No raw password, token, pairing code or plaintext secret
  is written to a Phase 14 record, export, support bundle or audit event.
- Validation workflows are read-only with respect to devices. They store
  technician-entered or system-derived evidence only, and all privileged API
  actions are gated by Phase 11 RBAC and the append-only hash-chained
  `SecurityAuditEvent` trail.
- Missing hardware evidence is reported as `not_run` or `unavailable` with a
  reason; it is never reported as a pass.

## Architecture

`app/services/pilot/` contains four modular services plus shared policy/reporting:

| Module | Responsibility |
| --- | --- |
| `pilot_validation_service.py` | Plans, runs, checklist items/results, redacted evidence metadata, signoff, blockers, waivers and known limitations |
| `feedback_incorporation_service.py` | Redacted pilot feedback, disposition links to validation items/blockers/regression refs, read-only view of Phase 10 `case_feedback` |
| `release_readiness_service.py` | Extends deployment preflight with evidence-derived RC gates and RC manifests |
| `deployment_package_service.py` | Writes redacted HTML/PDF/JSON/CSV packages and verifies artifact SHA-256 digests |
| `common.py`, `reporting.py` | Status policy, redaction helpers, safe paths and dependency-free report writers |

Persistence is additive in `app/models/pilot.py` and migrations
`006_phase14_pilot_release.py` (`down_revision = "005_phase11"`) and
`007_hardening_release_gaps.py` (`down_revision = "006_phase14"`).
`AdminAuditService.record_lifecycle()` is the Phase 14 audit extension. The RC
head is `007_hardening`; hardware result reasons and maintenance tables are
additive only.

## Status vocabulary

- Evidence/result: `pass`, `fail`, `warning`, `blocked`, `not_run`, `unavailable`.
- Signoff: `draft`, `in_progress`, `blocked`, `passed`, `passed_with_warnings`, `failed`.
- Blocker: `open`, `resolved`, `waived` (a waiver remains a warning and requires
  an actor, timestamp, justification and scope).
- Feedback disposition: `incorporated`, `deferred`, `rejected`, `needs_followup`.

Checklist items start as `not_run`. A `pass`/`fail`/`warning`/`blocked` result
requires an evidence reference. An `unavailable` result requires an explicit
limitation. Signoff requires a summary and unresolved-risk statement; it derives
the decision from checklist results rather than accepting a free-form verdict.

## Readiness gates

`GET/POST /api/pilot/readiness` derives every gate from real evidence:

1. `migrations` — `alembic_version` equals `007_hardening`.
2. `preflight` — Phase 11 `DeploymentReadinessService.check()`.
3. `rbac_admin_bootstrap` — Phase 11 auth status (legacy mode is `unavailable`).
4. `backup_restore` — stored backup record, manifest file and SHA-256.
5. `audit_integrity` — Phase 11 and Phase 10 hash chains.
6. `validation_evidence` — stored Phase 14 checklist statuses.
7. `hardware_pilot` — all eight required Android hardware case types must have
   real recorded evidence; absent evidence is `not_run`, unavailable evidence is
   `unavailable`, and a partial checklist cannot pass.
8. `feedback_incorporation` — stored feedback and dispositions.
9. `tests` — stored test-category evidence; no command output is fabricated.
10. `docs` — required phase documentation files.
11. `packaging` — Windows launch/build scripts, `MANIFEST.in`, package-data and UI asset.
12. `external_signing` — `unsigned_local_hash_chain` by default; only a configured
    HMAC key can change this gate.
13. `blockers_waivers` — open blockers block; waived blockers remain warnings.

Overall status is `blocked` on any `fail`/`blocked`, `passed_with_warnings` when
evidence is incomplete, and `passed` only when all gates pass. `ready` is true
only in the last case.

## API surface

Reads require the named permission after local admin bootstrap; before bootstrap
the existing legacy `administrator` rule applies. Body `role`/`actor` fields never
override a valid session.

- `GET /api/pilot`, `/capabilities`, `/plans`, `/plans/{id}`, `/runs`,
  `/runs/{id}`, `/items`, `/feedback`, `/dispositions`, `/blockers`,
  `/limitations`, `/readiness`, `/manifests`, `/manifests/{id}`, `/packages`,
  `/signature`, `/audit`, `/api/maintenance`, `/api/diagnostics/instrument-capabilities`.
- `POST /api/pilot/plans`, `/plans/{id}/runs`, `/items/{id}/result`,
  `/runs/{id}/evidence`, `/runs/{id}/signoff`, `/feedback`, `/feedback/{id}/link`,
  `/blockers`, `/blockers/{id}/resolve`, `/blockers/{id}/waive`, `/limitations`,
  `/readiness`, `/manifests`, `/packages`, `/packages/{id}/verify`.

Permissions are reused from Phase 11: `pilot.view`, `pilot.run`, `pilot.signoff`,
`release.view`, `release.prepare`, plus `audit.view` for Phase 14 audit history.
Maintenance adds admin-only `maintenance.view` and `maintenance.run`.

## Windows packaging and launch

- `scripts/launch_api.ps1` and `scripts/launch_api.cmd` launch the loopback API
  from the project root without touching VCS state.
- `scripts/run_tests.ps1` runs pytest, ruff, compileall and `alembic current`.
- `scripts/build_package.ps1` runs local checks, builds a wheel with `pip wheel`
  and calls `tools/build_release_artifacts.py` to write a version-stamped
  SHA-256 checklist. Code signing remains `not_configured` unless an external
  command hook is explicitly configured.
- `MANIFEST.in` and `[tool.setuptools.package-data]` include the static browser
  UI, phase docs, tools and launch scripts in source/wheel builds.
- Data remains under `%LOCALAPPDATA%\Penrose\MobileServiceLab` unless
  `PENROSE_DATA_DIR` is set. RC packages are written under `release_packages/`.

The application version, package version, API version, readiness metadata and
manifests all resolve to `0.11.0-rc1`. See `docs/RELEASE_HARDENING.md` for
hardware evidence, optional signing, instrument status and scheduler details.

## Verification

From the project root:

```powershell
python -m pytest -q
python -m ruff check .
python -m compileall -q app alembic tests tools
python -m alembic current
.\scripts\run_tests.ps1
```

Inline browser JavaScript syntax can be checked by extracting the `<script>`
block from `app/api/static/index.html` and running `node --check` on it.

## Known limitations

- Physical hardware has not been validated here: no real Android device, Wi-Fi
  ADB target, Bluetooth adapter or cable/port/hub matrix was exercised. Hardware
  gates remain `not_run`/`unavailable` with recorded reasons.
- Optional instrument drivers and hardware have not been physically validated;
  installed drivers only report enumeration capability.
- PySide6 may not be installed here; `python -m app.main --check` gives the exact
  startup capability result.
- Audit chains are SHA-256 hash-chained and tamper-evident locally. No external
  signing key/certificate is configured: manifests are
  `unsigned_local_hash_chain` and code signing is `not_configured`.
- The maintenance scheduler is in-process only; it runs only while the app is
  running. No OS-level Task Scheduler integration was implemented or tested.
