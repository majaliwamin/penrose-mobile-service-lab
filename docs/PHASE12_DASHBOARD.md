# Phase 12 — Integrated Penrose Service Lab Dashboard

Phase 12 adds a full-screen, dark-navy dashboard to the existing browser
workspace. It is an integrated tab in `app/api/static/index.html`, not a second
application and not an iframe. The desktop PySide6 application is unchanged.

## Visual composition

The layout follows the supplied screenshot at a high level:

- Full-bleed near-black/navy canvas with layered blue gradients, metallic blue
  panel borders, restrained gold accents and blue luminous details.
- Left rail with triangular Penrose mark, navigation items, quick actions and
  the `Penrose ScholarMW / Advancing Service Excellence` footer. The active
  Dashboard item uses a gold state. On small screens the rail becomes a drawer.
- Header with product name, `Professional Android Servicing • Diagnostics •
  Firmware Intelligence`, system-ready indicator, live clock and user/profile.
- Five KPI cards: Connected Devices, Firmware Packages, Verified Files, Issues
  Found and Recent Activity.
- Connected Android Device panel with a generic handset visual, real fields,
  battery/temperature meters and contextual actions.
- Firmware Repository Analytics with a brand bar chart, donut chart, percentages
  and period selector (7/30/90/all).
- Recent Activity feed, System Health gauge with check details and an explicit
  scoring formula, Firmware table with search/filters/sort/pagination,
  Performance Trends and Diagnostic Summary.

All displayed values are fetched at runtime. The screenshot's illustrative
numbers (for example `248`, `220`, `88.7%`, `14:32`) are not present in the
application code or UI.

## Data sources and semantics

The backend aggregator is `app/services/dashboard/service.py`. It is read-only
and reuses existing services and tables; it creates no parallel datastore.

| Dashboard item | Source | Rule |
| --- | --- | --- |
| Connected Devices | `DiagnosticsWorkspaceService.list_devices()` | Live ADB/Fastboot enumeration; placeholder serials `????????` and `0123456789ABCDEF` are excluded. Disconnected is explicit. |
| Device fields | `collect_device()` per-field provenance | Only values actually collected from the connected device are shown. Missing fields render `Unavailable` with their source/status. The handset drawing is explicitly generic. |
| Battery/temperature | `dumpsys battery` via existing safe command runner | Parsed from live output; no value is retained when no device is connected. CPU usage is not shown as a live gauge because no continuous telemetry stream exists. |
| Firmware Packages | `FirmwareRepository.overview()` / `list()` | Repository row count; 30-day change uses `imported_at`. |
| Verified Files | `signature_status == verified` | A calculated hash alone is not treated as authenticity. |
| Issues Found | Diagnostic results with `failed`/`warning`/`error`, invalid/incomplete archives, failed signatures, open QA defects | Subvalue states the denominator. |
| Recent Activity | Application audit, security audit, diagnostic sessions, report artifacts | Most recent 24-hour count for the KPI; feed shows source and timestamp. |
| Analytics | Firmware rows in the selected period | Counts by manufacturer, plus timeline buckets and percentages from those rows. |
| Health | `DeploymentReadinessService` checks + device state + recent session outcomes | Weighted share of healthy checks; unavailable/not-configured checks are excluded. A score appears only when at least 60 weight points are measurable, otherwise the panel says `Insufficient checks to score`. Weights: ADB 25, Fastboot 15, Device Connection 25, Stability 20, Local Service 15. |
| Performance | Evidence in stored `DiagnosticResult` rows: `cpu_utilisation_percent_since_boot`, `memory_utilisation_percent`, `battery_temperature_c` | Real recorded samples only. CPU/memory are cumulative-since-boot snapshots, not a continuous stream. With no samples the panel shows a clear no-data state. |
| Diagnostic Summary | Stored diagnostic results/findings in the selected period | Passed/warning/failed counts and the first recorded inspection step for warning/failed results. No inference from unrelated data. |
| Firmware table | Firmware repository rows | Server-side search, manufacturer/Android filters, sort and pagination. Verification badges are derived from archive/signature status. |

## API

Read-only endpoints, all requiring authentication after local admin bootstrap
and accepting the existing `X-Session-Token` / `Authorization: Bearer` /
`?token=` mechanisms:

- `GET /api/dashboard` — complete snapshot; `days`, `performance_days`,
  `diagnostic_days`, `limit`, `page`, `page_size`.
- `GET /api/dashboard/kpis`
- `GET /api/dashboard/device`
- `GET /api/dashboard/firmware-analytics?days=`
- `GET /api/dashboard/activity?limit=`
- `GET /api/dashboard/health`
- `GET /api/dashboard/firmware?search=&manufacturer=&android_version=&sort_by=&order=&page=&page_size=`
- `GET /api/dashboard/performance?days=`
- `GET /api/dashboard/diagnostic-summary?days=`

Period values must be `7`, `30`, `90` or `0` (all time); invalid values return
HTTP 400. Unknown dashboard paths return HTTP 404. Before first-run bootstrap,
legacy local role strings are accepted as in the rest of the application; after
bootstrap, request-body roles cannot grant access and a valid session is
required (`analytics.view` is the effective read permission).

Quick actions call existing workflows:

- **Connect Device** re-enumerates devices and refreshes the snapshot.
- **Run Diagnostics** calls `POST /api/diagnostics/session` and reports the
  recorded session id or the exact error.
- **Import Firmware** opens the existing guided import form; validation and
  storage remain in the existing importer.
- **View Reports** reads stored report artifacts and opens the diagnostics tab.

Buttons requiring `diagnostics.run`, `firmware.manage` or `audit.view` are
disabled in the UI when the signed-in role lacks them; the server remains
authoritative.

## Loading, empty and error states

- Initial and refresh states use `Loading…` text in each panel; the dashboard
  keeps the last successful data if a later refresh fails and displays the
  failure beside the refresh control.
- Empty firmware, activity, analytics, performance and diagnostic panels show
  explicit no-data messages.
- Disconnected device state shows no stale metrics and gives the ADB
  authorisation/connect instruction.
- Health checks that cannot be measured are labelled `unavailable` or
  `not_configured` and are visible in the check list.

## Verification

```powershell
python -m pytest tests/test_phase12_dashboard.py -q
python -m pytest -q
python -m ruff check .
python -m compileall -q app alembic tests tools
node --check <extracted-inline-script>
```

Manual browser check:

1. Start `python -m app.api.server --host 127.0.0.1 --port 8765`.
2. Open `http://127.0.0.1:8765/ui` and select **Dashboard** (default tab).
3. Confirm the dark rail, KPI row, device panel, charts, table, health formula,
   activity feed, performance and diagnostic summary render from live data.
4. Empty database: confirm zero counts, no-data panels, no device metrics and
   `Insufficient checks to score`.
5. Run a real read-only diagnostic with an owned, authorised Android device
   connected; confirm device fields and any recorded telemetry appear with
   provenance. Without a device, those fields stay `Unavailable`.
6. Change periods and firmware filters, page through the table, and exercise
   the quick actions. Confirm unauthorized actions stay disabled.
7. Bootstrap a local administrator, sign out and verify the dashboard requires
   authentication, then sign in again.

## Limitations

- No physical Android device, ADB/Fastboot action, flashing or telemetry capture
  was available during development; device-dependent fields are verified only
  through unit tests with stubbed enumeration.
- There is no continuous telemetry table. Performance Trends can only chart
  snapshots already stored as diagnostic evidence.
- The desktop PySide6 runtime is not installed in the validation environment;
  its Python sources were compile-checked but not launched.
- Browser verification uses static assertions and JSON API tests, not headless
  browser automation.
- System Health is a local readiness indicator, not a certified device safety
  assessment.
