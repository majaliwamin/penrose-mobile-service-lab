# Penrose Mobile Service Lab

Android diagnostics, firmware intelligence and controlled repair workflows. This
project combines:

- **Phase 6** — read-only Android diagnostics through ADB/Fastboot.
- **Phase 7** — local firmware repository, integrity checks, conservative metadata
  extraction and explainable compatibility assessment, with a PySide6 workspace.
- **Phase 8** — modular, evidence-based Android hardware diagnostics with advisory
  fault correlation, redaction, repair-record association and HTML/PDF reports.
- **Phase 9** — controlled, technician-initiated Android repair workflows with
  preflight gates, typed confirmations, bounded rollback, advisory verification
  and auditable reports.
- **Phase 10** — evidence-based QA workflows, case intelligence, compliance
  reporting and operational analytics built from stored Phase 8/9 records.
- **Phase 11** — local authentication, role-based access control, audited user
  administration, secure settings and explicit backup/restore.
- **Phase 12** — integrated dark service-lab dashboard backed by live,
  read-only aggregation of existing firmware, diagnostic, QA and security data.
- **Phase 13** — explicit multi-transport connectivity workspace for USB ADB,
  Fastboot, Wi-Fi ADB and unsupported Bluetooth, with technician-initiated actions.
- **Phase 14** — modular pilot validation, feedback incorporation, evidence-based
  release-candidate gates, redacted RC manifests/exports and Windows packaging.
- **RC hardening** — Android hardware evidence checklist, optional external
  signing, optional instrument capability status, artifact checksum build and an
  admin-only in-process maintenance scheduler.
- **Penrose Intelligence (Phase 1)** — hybrid assistant foundation with four local specialist roles, optional OpenAI-compatible cloud reasoning, bounded context, session/RBAC protection and analysis-only safety boundaries.
- **Phase 16 (increment 1)** — read-only Android device health snapshots over
  authorised USB/Wi-Fi ADB: build identity, battery status and /data storage,
  with typed command allowlists, live authorisation checks and audit evidence.
- **Phase 22 (increment 1)** — authenticated dead-phone intake and evidence-gated
  board-level assessment for unresponsive devices, including damaged/disconnected
  charging ports and real technician/instrument measurements. No universal
  electrical thresholds or unverified component diagnoses are used.

Phase 6–8 analysis is read-only. Phase 9 modifying actions are disabled by
default and require `PENROSE_REPAIR_ALLOW_MODIFYING=1` for the local process.
Phase 10 is always read-only with respect to devices. Phase 11 never modifies a
device and adds no IMEI, carrier or network tracking. No FRP, screen-lock,
bootloader, MDM, ownership or account bypass work is included, and no
mismatched firmware is flashed.

## Quick start (PowerShell, from this directory)

```powershell
python -m pip install -e ".[test]"
python -m pytest -q
ruff check .
python -m compileall -q app alembic tests tools
```

The same checks, plus Alembic upgrade/downgrade/upgrade and a wheel build, run
automatically in GitHub Actions on pushes and pull requests
(`.github/workflows/ci.yml`).

Phase 6 diagnostics CLI:

```powershell
python -m app.engines.android_diagnostics --list
python -m app.engines.android_diagnostics --all --logs 150 --output report.json
```

Phase 7/8/9 desktop workspace (requires the optional UI dependency):

```powershell
python -m pip install -e ".[ui]"
python -m app.main
```

Optional external instrument drivers:

```powershell
python -m pip install -e ".[instruments]"
```

Without those drivers, instrument discovery reports explicit `unavailable`
states; installed drivers still report `protocol_status: unsupported` and
`physical_validation: not_run`. No simulated readings are produced.

Local browser workspace + JSON API (loopback only):

```powershell
python -m app.api.server --host 127.0.0.1 --port 8765
# or, from PowerShell:
.\scripts\launch_api.ps1
```

Then open `http://127.0.0.1:8765/` (or `/ui`) in a browser. The workspace opens
on the integrated **Dashboard** tab and also includes Firmware, Hardware
Diagnostics, Technician Workspace, QA & Compliance and Administration tabs.
The browser workspace is split into `index.html`, `styles.css` and `app.js`,
served only through the allowlisted `/static/<name>` route. See
[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) for module boundaries.
Non-browser clients receive the JSON API index at `/`, including the
`/api/dashboard*`, `/api/connectivity/*`, `/api/pilot/*`, `/api/diagnostics/*`,
`/api/repair/*`, `/api/quality/*`, `/api/auth/*` and `/api/admin/*` routes.

Runtime state (SQLite database, logs, backups) defaults to
`%LOCALAPPDATA%\Penrose\MobileServiceLab` on Windows and
`~/.penrose-mobile-service-lab` elsewhere. Override it with `PENROSE_DATA_DIR`
or `.\scripts\launch_api.ps1 -DataDir <path>`. Give each checkout its own
directory when two servers run at the same time; otherwise both processes
contend for the same database and log file.

Controlled repair workflows stay blocked unless explicitly enabled for the
local process, after reviewing the warnings and confirming authorisation:

```powershell
$env:PENROSE_REPAIR_ALLOW_MODIFYING = "1"
python -m app.api.server --host 127.0.0.1 --port 8765
```

Use the Technician Workspace in this order: create plan → run preflight → type
`CONFIRM REPAIR <plan id>` and acknowledge warnings → confirm → execute →
verify → export report. Remove the environment variable and restart when
finished:

```powershell
Remove-Item Env:PENROSE_REPAIR_ALLOW_MODIFYING
```

Database migrations:

```powershell
alembic upgrade head
alembic current
```

Phase 10 QA/compliance manual check:

```powershell
python -m app.api.server --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/ui`, select **QA & Compliance**, then refresh the
QA queue. With an empty database the workspace reports `no_eligible_cases` and
`insufficient_data`; it never invents sample findings. QA reviews require a
stored verification or an explicit ready-for-QA state. Compliance exports are
permission-aware and require the redaction acknowledgement checkbox. Historical
similar-case results are labelled evidence-linked patterns, not diagnoses or
guaranteed fixes.

Phase 11 security/bootstrap manual check:

```powershell
python -m app.api.server --host 127.0.0.1 --port 8765
```

Open `http://127.0.0.1:8765/ui`, select **Administration**, and on first run
create the local administrator with a password of at least 6 characters (raise
the floor with `PENROSE_MIN_PASSWORD_LENGTH`; usernames are 3-30 characters by
default, change the ceiling with `PENROSE_MAX_USERNAME_LENGTH`).
Store that password securely — it is never displayed again and there is no
recovery key. Sign out, sign in as a created technician, and confirm that user,
settings and backup actions are refused. Sign back in as administrator, create
a backup, validate it, verify restore is blocked without explicit confirmation,
then restore with confirmation. Use **Verify hash chain** to check the
append-only audit trail, and export a redacted support bundle to inspect
masked secret status. Scripted clients can call `POST /api/auth/bootstrap` or
`POST /api/auth/login` and send the returned token as `X-Session-Token` (or
`Authorization: Bearer <token>`) on protected requests. `GET /api/auth/permissions`
returns the signed-in role and effective permissions; the browser and desktop
Administration tabs use it to disable unauthorized actions while the server
remains authoritative. Startup runs a preflight and exits with a clear error
before binding if a blocking check such as an unwritable data directory fails.

Phase 13 connectivity manual check:

```powershell
.\scripts\launch_api.ps1
```

Open `http://127.0.0.1:8765/ui`, sign in, and select **Connectivity**. Use
**Toolchain diagnostics** to confirm the resolved `adb` and `fastboot` paths and
their `version` lines before connecting a device. Optional overrides can be set
in **Connectivity settings** or with `PENROSE_CONNECT_ADB_PATH` and
`PENROSE_CONNECT_FASTBOOT_PATH`; legacy `ADB_PATH` and `FASTBOOT_PATH` remain
supported. A configured missing file is reported as unavailable instead of
silently falling back to `PATH`. These settings are process-local and audited.
Use **Check USB detection** if no device appears: it reports the real ADB and
Fastboot state with masked serials and next steps. No device is claimed unless
the local tools enumerate it.

Phase 14 pilot/release manual check:

```powershell
alembic upgrade head
.\scripts\launch_api.ps1
```

Open `http://127.0.0.1:8765/ui`, sign in (or create the local administrator),
and select **Pilot & Release**. Create a validation plan, start a run, record
each checklist result with a real evidence reference, attach a redacted evidence
SHA-256, then sign off with an explicit summary and unresolved risks. Add pilot
feedback and link it to a checklist item or blocker. In **Readiness**, evaluate
gates, generate an RC manifest and a redacted HTML/PDF/JSON/CSV package, then
verify the package checksums. `not_run`/`unavailable` gates are displayed
explicitly; no hardware result is claimed without stored evidence.

Hardware evidence steps are listed under **Load hardware instructions** and in
`docs/RELEASE_HARDENING.md`. No physical validation is claimed by the software.
The **Maintenance** tab is admin-only and its scheduler runs only while the app
process is alive; **About** shows version, signing, instrument and scheduler
status.

Run the full RC check set with:

```powershell
.\scripts\run_tests.ps1
```

Build a version-stamped artifact checklist (and optionally a wheel) with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build_package.ps1
python -m app.main --check
```

## Remote device workstation (browser QR and Android agent)

Phase 24 supports two distinct QR connection modes. The feature remains
opt-in: set `PENROSE_PHASE24_REMOTE_WORKSTATION=1` before starting the API.

### Browser Connect — no mobile app installation

1. Configure `PENROSE_WORKSTATION_URL` to the externally reachable HTTPS
   origin for the workstation (for example, `https://penrose.example`).
   Browser pairing requires HTTPS; a plain HTTP LAN address is not accepted.
2. Open `/remote-workstation`, tick the owner-authorisation checkbox and press
   **Browser QR (no app)**.
3. Scan the QR code with the phone camera. It opens `/mobile-connect` in the
   phone browser. The QR secret is carried in the URL fragment, not sent in the
   page request or ordinary server access logs.
4. The phone owner reviews the scope and taps **I agree — pair this browser**.
   The one-time code expires after 180 seconds and can be redeemed only once.
5. Penrose receives a bounded browser/device profile: user-agent hint,
   platform hint, language, screen dimensions, timezone, touch-point count and
   browser-reported hardware capability hints.

Browser Connect does not install software and does not grant access to IMEI,
Android system logs, private files, ADB, remote input, unrestricted screen
capture or motherboard-level hardware data. It is a browser pairing and
capability-reporting channel, not an Android agent connection. Browser
geolocation, camera and microphone are not requested by this first version.

### Advanced Android Agent — optional APK

1. Build the agent APK:
   `powershell -NoProfile -ExecutionPolicy Bypass -File scripts/build_android_agent.ps1`.
2. Configure a reachable HTTPS `PENROSE_WORKSTATION_URL`, open
   `/remote-workstation`, authorise the session and press **Connect with Agent
   QR**.
3. Install the optional Penrose Remote Agent APK on the phone and scan the QR.
   The agent redeems the one-time enrollment and asks for Android's explicit
   MediaProjection screen-capture consent.
4. The session is considered streaming only after its authenticated TLS
   handshake succeeds. This mode provides deeper Android device profile data
   and live screen capture, subject to the on-device consent prompt.

For either mode, use a trusted network and keep the workstation patched. The
agent mode uses a TLS certificate fingerprint pinned in its QR enrollment.
Browser pairing and agent enrollment use separate tokens and separate
redemption paths; browser tokens never disclose Android-agent stream secrets.

See [Phase 24 remote device workstation](docs/PHASE24_REMOTE_DEVICE_WORKSTATION.md)
and the [agent README](android/penrose-agent/README.md) for further permissions,
limitations and troubleshooting.

## Documentation

- [Architecture and module boundaries](docs/ARCHITECTURE.md)
- [Phase 24 remote device workstation](docs/PHASE24_REMOTE_DEVICE_WORKSTATION.md)
- [Phase 6 diagnostics](README_PHASE6.md)
- [Phase 7 firmware subsystem](docs/PHASE7_IMPLEMENTATION.md)
- [Phase 8 hardware diagnostics](docs/PHASE8_IMPLEMENTATION.md)
- [Phase 9 controlled repair workflows](docs/PHASE9_IMPLEMENTATION.md)
- [Phase 10 QA, case intelligence and compliance](docs/PHASE10_IMPLEMENTATION.md)
- [Phase 11 security, administration and backup](docs/PHASE11_IMPLEMENTATION.md)
- [Phase 12 integrated service lab dashboard](docs/PHASE12_DASHBOARD.md)
- [Phase 13 multi-transport connectivity](docs/PHASE13_MULTI_TRANSPORT.md)
- [Phase 14 pilot validation and RC packaging](docs/PHASE14_RELEASE_CANDIDATE.md)
- [RC hardening: hardware, signing, packaging and maintenance](docs/RELEASE_HARDENING.md)
- [Phase 16 Android diagnostics](docs/PHASE16_ANDROID_DIAGNOSTICS.md)
- [Phase 22 dead-phone assessment](docs/PHASE22_DEAD_PHONE_ASSESSMENT.md)
- [Penrose Intelligence Phase 1](docs/PENROSE_INTELLIGENCE_PHASE1.md)
- [Phase 26 remote email registration](docs/PHASE26_EMAIL_REGISTRATION.md)
- [Third-party components and SBOM](docs/SBOM.md)

## Data location

By default, SQLite data and logs are written under `%LOCALAPPDATA%\Penrose\MobileServiceLab`.
Set `PENROSE_DATA_DIR` to use another directory.

### PostgreSQL and email registrations

The default workspace stays on SQLite. To use PostgreSQL, install the optional
driver and set one environment variable:

```powershell
pip install -e ".[postgres]"
$env:PENROSE_DATABASE_URL = "postgresql://user:password@host:5432/penrose"
python -m alembic upgrade head
```

Remote email registrations are stored in the additive `email_registrations`
table via `POST /api/registrations` (public, consent required). Listing,
verification and archival require an administrator (`user.manage`). See
[docs/PHASE26_EMAIL_REGISTRATION.md](docs/PHASE26_EMAIL_REGISTRATION.md).

## Safety

- Diagnostics and firmware analysis are read-only; the Phase 8 safe command
  runner uses a strict allowlist and never modifies a device.
- Firmware hashes are calculated for integrity comparison only; a calculated
  SHA-256 is **not** proof of authenticity.
- Cryptographic signature verification is reported separately and is unavailable
  unless trusted OEM signature data is supplied.
- Compatibility results are advisory only and never override missing or
  contradictory identity information.
- Phase 9 uses named operations only. API/UI clients cannot supply executables
  or arguments. Every modifying step requires a passed preflight, a typed
  confirmation, a matching serial and a redacted audit record.
- No automatic retry is performed. Rollback is a bounded safe reboot action,
  not a restore of overwritten partitions or user data.
- Phase 10 never invokes device-modifying commands. QA, case intelligence,
  compliance and analytics read stored evidence only; missing evidence is
  shown explicitly. Similar-case results are not diagnoses or guarantees.
- Sensitive identifiers are masked/redacted in displays and exports. Compliance
  packages include a privacy/redaction note and a SHA-256 integrity manifest.
- Phase 11 stores Argon2id password hashes (with transparent migration of legacy
  PBKDF2-HMAC-SHA256 hashes) and SHA-256 session token digests; no plaintext password or raw token is persisted. Secrets are
  environment-variable references only. Security actions are recorded in a
  separate append-only SHA-256 audit chain.
- Backups are local-only packages with manifests and checksums. Restore requires
  a permission, explicit confirmation, validation and a pre-restore safety
  backup; it never modifies a device.
- The dashboard never invents device state, activity, telemetry or health.
  Empty and unavailable sources are shown explicitly. Its health score is a
  weighted local readiness indicator with a published formula, not a device
  safety certification.
- No automatic retry, flashing, partition write or silent restore overwrite is
  performed.


### Dead Phone Laboratory (Phase 22.3)

Open the integrated technician workspace at `/dead-phone` from the application navigation. It provides device intake, explicit ADB/Fastboot/raw USB discovery, manual evidence-backed electrical measurement capture, bench-supply safety gates, and conservative assessment output. It requires an authenticated Penrose session with the appropriate diagnostic permissions. It does not provide live instrument readings, permanent case history, or automatic component-fault diagnosis.


## Remote Workstation, browser QR and Find My Phone

The Remote Workstation has a **Browser Connect** QR flow that opens in the
phone's existing browser; it does not require installing an Android app. This
mode provides a consent page and limited browser metadata only. It does not
grant ADB, Android system access, IMEI, screen capture or remote control.

For an HTTPS connection to a local workstation, use the restricted tunnel
launcher documented in
[docs/BROWSER_PAIRING_HTTPS_TUNNEL.md](docs/BROWSER_PAIRING_HTTPS_TUNNEL.md).
It requires the official \`cloudflared\` executable to already be installed.
The tunnel forwards only the mobile consent page, browser pairing routes and
three narrow Find My Phone agent routes. It does not publish the full
workstation API. Keep the workstation process and tunnel running while the
temporary URL is in use.

**Find My Phone** is a separate, opt-in Android-agent workflow. The signed-in
owner registers a device in the Penrose dashboard, then enters the one-time
pairing code and HTTPS server URL in the Penrose Android agent. The agent asks
for Android location permission and reports location through a visible
foreground service. Location updates stop when the user stops the service or
revokes permission. Removing a device revokes its agent token and deletes its
stored location history. Pairing attempts are rate-limited.

## Embedded screen viewing

The Screen Mirroring panel displays ADB screenshots inside the Penrose browser
workspace, refreshing approximately once per second. It does not require a
separately installed scrcpy executable. The default is view-only; touch,
keyboard and text input remain disabled until the technician explicitly
enables control for that session. This is a screenshot-refresh preview rather
than a high-frame-rate WebRTC video stream.

## Hardware evidence boundary

The hardware intelligence catalogue and PCB verification workflow accept
exact manufacturer/model/variant/board-revision evidence with provenance and
independent review. A connected handset's model string alone is not enough to
select a motherboard diagram. The Galaxy M13 board catalogue remains empty
until a verified board revision and approved PCB reference are available; no
generic or guessed diagram is displayed.
