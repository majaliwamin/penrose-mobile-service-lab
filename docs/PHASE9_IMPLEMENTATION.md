# Phase 9 — Controlled Android Repair Workflows

## Scope and safety boundary

Phase 9 adds controlled, technician-initiated repair workflows on top of the
existing Penrose Mobile Service Lab. It extends Phases 1–8 in place; it does not
create a parallel project and does not alter the Phase 6/8 read-only adapters,
the Phase 7 firmware repository, integrity engine, compatibility engine,
Phase 8 diagnostics, repair records, reports or HTML/PDF helpers.

The existing diagnostics and firmware analysis lanes remain read-only. A
separate, operation-scoped command gateway handles modifying work. No modifying
command is available by default: the process must be started with
`PENROSE_REPAIR_ALLOW_MODIFYING=1`. Even then, execution requires a plan, a
passed preflight, an explicit typed confirmation, a matching bench serial and a
catalog operation ID. API/UI clients can never supply an executable path or a
command argument list.

This phase does **not** implement, revisit or infer FRP, screen-lock,
bootloader, MDM, ownership or device-protection bypass. It will not flash
mismatched or untrusted firmware, and it does not attempt to defeat a locked
bootloader. A locked or unknown bootloader state is a hard block for partition
flashing.

## Components

| Path | Responsibility |
| --- | --- |
| `app/services/repair/action_catalog.py` | Named modifying operations, fixed argument builders, warnings, opt-in policy and confirmation phrase |
| `app/services/repair/command_gateway.py` | Confirmation-bound command gateway; separate from the Phase 8 `SafeCommandRunner` |
| `app/services/repair/preflight.py` | Device, assertion, bootloader and firmware gate with evidence-backed checks |
| `app/services/repair/verification.py` | Advisory before/after diagnostic comparison |
| `app/services/repair/reporting.py` | Redacted repair HTML and dependency-free PDF writers |
| `app/services/repair/service.py` | `RepairWorkspaceService` facade shared by API, browser and desktop UIs |
| `app/services/repair/__init__.py` | Public Phase 9 imports |
| `app/models/repair.py` | Additive plans, preflights, confirmations, steps, rollbacks, verifications and report artifacts |
| `alembic/versions/003_phase9_repair_workflows.py` | Additive Phase 9 migration |
| `app/api/server.py` | `/api/repair/*` loopback routes and service wiring |
| `app/api/static/index.html` | Browser Technician Workspace tab |
| `app/ui/main_window.py` | Desktop Technician Workspace tab with a `QThread` worker |
| `tests/test_phase9_repair.py` | Synthetic/mocked tests; no physical phone required |

## Named operations

`GET /api/repair/capabilities` returns the live catalogue and policy. Every
entry maps to a fixed argument array; the serial is validated before use and
all file paths are resolved from the firmware repository, not from API input.

| Operation | Executable | Risk | Notes |
| --- | --- | --- | --- |
| `device.reboot_recovery` | `adb` | low | `adb -s <serial> reboot recovery` |
| `device.reboot_bootloader` | `adb` | medium | Reboot into Fastboot; no unlock attempt |
| `firmware.sideload` | `adb` | high | Recovery/sideload only; repository ZIP/OTA package required |
| `firmware.flash_partition` | `fastboot` | high | One allowlisted partition; unlocked bootloader and identity-matched package required |
| `device.fastboot_reboot` | `fastboot` | low | Safe Fastboot exit; used as automatic rollback after a failed flash |

Flash partitions are limited to `boot`, `recovery`, `vbmeta`, `dtbo`, `system`,
`vendor`, `product` and `super`. Bootloader variables used by preflight are
limited to `unlocked`, `product`, `model`, `board`, `hwrev`, `serialno` and
`max-download-size`.

## Policy gate

Modifying work is disabled unless `PENROSE_REPAIR_ALLOW_MODIFYING=1` (or an
equivalent truthy value) is present in the process environment. The same check
is enforced in the workspace facade and again immediately before every gateway
invocation, including rollback. With the flag absent, planning, preflight,
confirmation, verification and reporting can still be recorded, but execution
and rollback fail with `ModifyingActionsDisabled`.

The command gateway requires a proof object containing `confirmed`, a
confirmation ID and a confirmation digest. It calls the underlying runner with
`shell=False`, a fixed executable, fixed arguments and a bounded timeout. There
are no retries and no arbitrary command endpoint.

## Preflight

`POST /api/repair/preflight` builds a deterministic, timestamped report. Checks
include:

- serial format and digest binding to the plan;
- technician assertions: owner authorisation, no foreign MDM management, no
  FRP/ownership-lock bypass, backup/data-loss acceptance and bench identity
  verification;
- `adb` / `fastboot` tool availability;
- detected device mode against each operation's allowed modes;
- Phase 8 session identity match for the bench serial;
- battery level from the diagnostic session (`battery_level_percent`), with a
  minimum of 35% for firmware work;
- Fastboot `unlocked` evidence for partition flashing, with locked or unknown
  states treated as blockers;
- firmware format, repository record, recalculated SHA-256/size, trusted source
  classification (`official`, `oem`, `carrier`), archive validity, signature
  state, compatibility identity and partition evidence.

A failed signature is a hard block. An unavailable signature is a warning: a
hash proves repository integrity only, not authenticity. Compatibility results
that are incompatible, insufficient or identity-mismatched are hard blocks;
`possibly compatible` is allowed with an explicit warning for technician
review. The passed preflight's digest is later bound to the confirmation and
execution.

## Confirmation and execution

The typed phrase is generated from the plan ID:
`CONFIRM REPAIR <plan id>`. Recording a confirmation requires:

- the latest preflight for the plan to have status `pass`;
- the exact typed phrase;
- explicit warning acknowledgement;
- all required assertions.

The confirmation digest binds the plan actions, serial digest, preflight digest
and phrase. Any later change invalidates execution. Execution also verifies
that the observed serial still matches the plan and that the plan has not
already been executed or reached a terminal status. A second execution attempt
is rejected; a new plan is required for a new attempt.

Each step records the actor, redacted command snapshot, exact command digest,
start/finish timestamps, redacted result, error and status. A failure stops the
workflow immediately. There is no automatic retry. Audit events cover plan
creation, preflight, confirmation, execution start, each step, failures,
rollback attempts, verification and report export.

## Rollback

A failed firmware step triggers a bounded safe rollback operation when one is
declared in the catalogue: reboot out of Fastboot after a failed flash, or
reboot into recovery after a failed sideload. If no rollback operation is
declared, a `rollback_unavailable` record is still written. Manual rollback
requires an active confirmation, its passed preflight still being the latest
preflight, and a matching serial digest. Rollback is a best-effort safe exit;
it does not restore overwritten partitions or user data.

## Advisory verification

`POST /api/repair/verify` compares the Phase 8 before-session with an
after-repair session. It reports resolved, persistent and new advisory findings,
changed tests and new failures, producing `passed`, `failed` or `inconclusive`.
The result is explicitly marked `advisory_only`; diagnostic correlations are
not confirmed hardware failures, and the comparison does not certify internal
component condition.

## Reports

`POST /api/repair/report` exports `html` or `pdf`. Reports contain the plan,
warnings, preflight checks and blockers, redacted command/result evidence,
step timeline, rollback attempts, advisory verification and the applicable
redaction note. Files are written under `%LOCALAPPDATA%\Penrose\MobileServiceLab\repair_reports`
(or under `PENROSE_DATA_DIR`) and registered with a SHA-256 checksum. The full
filesystem path is retained only in the local report artifact record, not in
the audit event.

## Persistence

Migration `003_phase9` adds `repair_plans`, `repair_preflights`,
`repair_confirmations`, `repair_step_executions`, `repair_rollbacks`,
`repair_verifications` and `repair_reports`. It checks for existing tables and
indexes before creating them, preserving Phase 7/8 tables and rows.
`init_db()` registers the same models for fresh databases. Raw serials, full
command arguments, credentials and raw command output are not persisted;
masked identifiers, digests and bounded redacted text are used instead.

## Local JSON API

In addition to the Phase 7/8 endpoints, the loopback API exposes:

- `GET /api/repair/capabilities` — policy, tools and operation catalogue;
- `GET /api/repair/plans` — plan history;
- `GET /api/repair/plan/{id}` — full plan detail;
- `GET /api/repair/preflight/{id}`, `GET /api/repair/confirmation/{id}`,
  `GET /api/repair/verification/{id}`, `GET /api/repair/report/{id}` — records;
- `GET /api/repair/steps`, `GET /api/repair/rollbacks`,
  `GET /api/repair/reports` — filtered histories;
- `POST /api/repair/plan` — create a plan from named operations;
- `POST /api/repair/preflight` — run the gate;
- `POST /api/repair/confirm` — record typed confirmation;
- `POST /api/repair/execute` — execute the confirmed plan;
- `POST /api/repair/rollback` — manually request a bounded rollback;
- `POST /api/repair/verify` — record advisory before/after verification;
- `POST /api/repair/report` — export HTML or PDF.

`build_server(..., repair=...)` reuses a supplied diagnostics service and
firmware workspace so the same policy state is shared across all APIs.

## User interfaces

The browser workspace adds a dark **Technician Workspace** tab with blocked
state banner, operation selection, assertions, plan/preflight/confirmation
views, step table, manual rollback, advisory verification and report export.
The desktop PySide6 window adds the same tab with a `QThread` worker so service
calls do not block the UI thread. Both interfaces select catalog IDs only.

Restart the local server and any open desktop application after changing API or
UI code.

## Manual launch

Diagnostics/firmware analysis only (default and recommended starting point):

```powershell
python -m app.api.server --host 127.0.0.1 --port 8765
```

To permit modifying work, set the opt-in for that process only, after reviewing
the warnings and confirming authorisation:

```powershell
$env:PENROSE_REPAIR_ALLOW_MODIFYING = "1"
python -m app.api.server --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/` and select **Technician Workspace**. Create a
repair record and a Phase 8 diagnostic session first, then use the tab in this
order: create plan → run preflight → review warnings and type
`CONFIRM REPAIR <plan id>` → confirm → execute → verify → export report. Remove
the environment variable and restart the service when repair work is finished:

```powershell
Remove-Item Env:PENROSE_REPAIR_ALLOW_MODIFYING
```

The desktop client remains:

```powershell
python -m pip install -e ".[ui]"
python -m app.main
```

## Tests and validation

```powershell
python -m pytest -q
ruff check .
python -m compileall -q app alembic tests tools
alembic upgrade head
alembic current
```

The Phase 9 suite uses a mocked command runner, mocked diagnostics, a temporary
SQLite database and synthetic firmware/diagnostic data. It covers arbitrary
operation rejection, the environment opt-in, confirmation proofs, redaction,
the full workflow, repository-bound firmware selection, locked bootloader and
mismatched-device blocks, failed-step rollback, no automatic retry, report
checksums, audit events and API enforcement without the opt-in. No physical
phone is required.

## Known limitations

- No physical Android device was connected during validation; ADB/Fastboot
  execution is verified only through the test double.
- PySide6 is optional and was not installed in the validation environment; the
  desktop tab is syntax-compiled and import-tested only when available.
- Firmware authenticity is not proven unless trusted signature data was
  supplied before import. A matching hash is integrity evidence only.
- Rollback is limited to safe reboot actions; it cannot restore written
  partitions, recover deleted data or reverse an interrupted OTA.
- Post-repair verification is advisory and depends on technician-collected
  Phase 8 sessions; missing or manual observations remain explicit.
- No bootloader, FRP, MDM, ownership or device-protection bypass is available,
  and no such workflow is inferred from diagnostic evidence.
