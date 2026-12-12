# Architecture

Penrose is a **modular monolith**. Domain logic lives in independent service
packages; the HTTP API, the PySide6 desktop UI and the browser UI are thin edges
that compose those services. There is no message broker, no second process and
no network dependency at runtime.

```
app/
  core/        cross-cutting infrastructure: config, database, logging,
               audit chain and shared redaction
  models/      SQLAlchemy models (one module per bounded record set)
  engines/     device-facing engines (read-only Android diagnostics)
  services/    domain packages; the source of truth for behaviour
  api/         local HTTP edge: application composition, handler, route mixins, static UI
  ui/          PySide6 edge: window shell plus one module per tab
  resources/   curated reference data (board catalogues, instructions)
alembic/       schema migrations; one revision per phase
tests/         behaviour tests, one file per phase plus API/UI utilities
docs/          per-phase design records and this architecture note
```

## Deployment direction: accepted hybrid target

The current implementation described below remains a **single-process modular
monolith**. That is the current-state description, not the final deployment
decision. The accepted target is a hybrid architecture: a separate local
workstation Device Agent owns hardware access, while selected remote-capable
bounded contexts become independently deployable services. The desktop and
browser clients remain separate presentation edges.

The workstation Device Agent is distinct from the existing Android
MediaProjection capture APK: the APK runs on the handset, while the Device
Agent runs on the computer connected to the handset. Safe device operations
must continue locally when platform services or the internet are unavailable.

The migration must be incremental and contract-led. Identity/Registration is
the first platform-service candidate; the local Device Agent boundary is the
first hardware boundary. Do not split every package into a process, introduce
a broker without an asynchronous use case, or remove the current in-process
compatibility path before parity and rollback tests pass.

The first runnable boundaries are documented in [the workstation Device Agent](../app/device_agent/) and [Identity Service runbook](IDENTITY_SERVICE.md). Identity is currently a separate process over the existing security facade; the compatibility API has not yet been switched to call it, and its database is not yet independently owned.\n\nSee [ADR — Hybrid architecture](ADR_HYBRID_ARCHITECTURE.md) for the accepted
topology, service ownership, security requirements, migration sequence and
acceptance gates.

## Layers and allowed dependencies

| Layer | May import | Must not import |
| --- | --- | --- |
| `app.core` | stdlib, SQLAlchemy | services, api, ui |
| `app.models` | `app.core` | services, api, ui |
| `app.services` | `app.core`, `app.models`, sibling services | `app.api`, `app.ui` |
| `app.engines` | `app.core` | `app.api`, `app.ui` |
| `app.api` | any service package | `app.ui` |
| `app.ui` | any service package | `app.api` |

Services never import the HTTP layer. This keeps a service callable from a test,
the API and the desktop UI without change, and it is what makes the monolith
modular rather than merely large.

## Shared infrastructure (`app/core`)

- `database.py` selects SQLite (default) or PostgreSQL from
  `PENROSE_DATABASE_URL`, applies SQLite pragmas, and initialises the schema.
  Behaviour stays identical on both engines; SQLite remains the default so a
  workstation needs no external service.
- `redaction.py` is the single implementation of identifier masking. It lives in
  `core` because diagnostics, quality, security and API responses all redact.
  `app/services/diagnostics/redaction.py` re-exports it for backwards
  compatibility with older imports.
- `audit.py` owns the append-only firmware audit trail; security auditing lives
  in `app/services/security/admin_audit_service.py`.
- `config.py`, `logging.py` hold process configuration and structured logging.

## Domain services (`app/services`)

Each package owns one bounded capability and exposes a service class:

| Package | Responsibility |
| --- | --- |
| `firmware` | repository, integrity, metadata, compatibility and imports |
| `diagnostics` | hardware evidence, reports, dead-phone assessment |
| `repair` | plans, preflight gates, confirmations, execution, verification |
| `quality` | QA review, case intelligence, compliance and analytics |
| `security` | authentication, RBAC, settings, backup/restore, admin audit |
| `dashboard` | read-only aggregation of the other services |
| `connectivity` | USB/Fastboot/Wi-Fi ADB transport and toolchain checks |
| `pilot` | pilot validation, feedback, release readiness and packaging |
| `maintenance` | in-process admin scheduler |
| `intelligence` | Penrose Intelligence analysis sessions and providers |
| `remote_workstation` | remote device sessions, streams and evidence |
| `registration` | remote email registrations and moderation |

Device-modifying work is confined to `repair` and stays gated behind an explicit
process opt-in. Everything else is read-only with respect to devices.

## HTTP edge (`app/api`)

`application.py` is the service composition and HTTP-server lifecycle root; `handler.py` owns HTTP request handling; `server.py` is the CLI/startup-preflight entry point. The handler is not imported by any service or route module:

- `application.py` composes the service instances and starts `FirmwareAPIServer`.
- `FirmwareAPIHandler` inherits one mixin per bounded HTTP surface from
  `app/api/routes/`, plus `BaseHTTPRequestHandler`.
- `_get()` fans out to route methods in a fixed order and stops at the first
  non-`None` result; `_post()` dispatches permission-sensitive routes first,
  enforces the shared permission map, then runs the remaining route methods.
- Shared helpers (`_identity`, `_as_int`, `_query_value`, `_send_html`,
  `_send_bytes`, …) stay on the handler so every mixin can use them.
- `app/api/errors.py` holds `APIError` so mixins can raise it without importing
  `server.py` (which would create a cycle).
- `app/api/routes/pages.py` serves HTML pages, allowlisted static assets and the
  streaming remote endpoints. Streaming handlers write their own response and
  return immediately, so no route can send a second response.

The browser workspace is split rather than one giant document:

| File | Contents |
| --- | --- |
| `static/index.html` | markup only |
| `static/styles.css` | all styling |
| `static/app.js` | browser entry point, feature composition and remaining feature event wiring |
| `static/core.js` | shared browser state, session handling, API client and formatting primitives |
| `static/dashboard.js` | dashboard data loading, rendering, analytics visualisations and quick actions |
| `static/connectivity.js` | USB, Wi-Fi ADB, remote pairing and transport discovery workflows |
| `static/quality.js` | QA queue, reviews, defects, case intelligence, compliance and analytics UI |
| `static/security.js` | authentication state, permissions, user administration and backup controls |
| `static/pilot.js` | pilot validation, feedback, release readiness and signing workflows |
| `static/diagnostics.js` | device selection, diagnostic sessions, evidence, history and report export |
| `static/repair.js` | repair plans, assertions, preflight, controlled actions and report export |
| `static/mirroring.js` | Android screen discovery, frame polling and consent-bound input controls |
| `static/intelligence.js` | Penrose Intelligence chat, status and device-snapshot context workflows |
| `static/repository.js` | firmware overview, repository filtering, package inspection and refresh operations |
| `static/maintenance.js` | scheduler controls, job actions, application information and capability summaries |

The browser entry point is an ES module and imports shared primitives from `core.js` plus feature factories from `dashboard.js`, `connectivity.js`, `quality.js`, `security.js`, `pilot.js`, `diagnostics.js`, `repair.js`, `mirroring.js`, `intelligence.js`, `repository.js` and `maintenance.js`; the static route allowlist includes both dependencies. The dashboard module receives its cross-feature callbacks explicitly, rather than reaching into the entry point through global variables. The wheel package explicitly includes HTML, CSS and JavaScript assets so installed distributions behave like source checkouts.

`/static/<name>` serves **only** names in the `STATIC_ASSETS` allowlist. Any
other name, including `index.html` or a traversal attempt, returns `404`.

## Desktop edge (`app/ui`)

`main_window.py` builds the shell and tabs. Each tab is a self-contained module
under `app/ui/tabs/` with its own widgets, workers and service handle:

- `device_diagnostics.py`
- `hardware_diagnostics.py`
- `technician_workspace.py`
- `quality.py`
- `security_admin.py`

The UI requires the optional `ui` dependency group; the API and services do not.

## Adding a feature

1. Put behaviour in the owning service package. Add a method to the package's
   service class and cover it with a test under `tests/`.
2. Add a model only if a new record set is genuinely needed. Otherwise extend an
   existing model or store evidence in an existing table.
3. If the schema changes, add a new Alembic revision in `alembic/versions/`.
   Never edit an applied migration; keep upgrades additive and make downgrades
   reversible.
4. Expose it over HTTP by adding a method to the matching
   `app/api/routes/<domain>.py` mixin. Return a `(status, payload)` tuple, or
   `None` when the route does not match. Raise `APIError` for failures. Do not
   import `server.py`.
5. If it is a new bounded HTTP surface, add a mixin module and list it in
   `app/api/routes/__init__.py` and in the handler's bases and dispatch order.
6. Expose it in the browser UI by editing `static/index.html` for markup,
   `static/styles.css` for styling and `static/app.js` for behaviour. Keep the
   three files in sync; tests assert against their combined source.
7. Expose it in the desktop UI by adding a tab module under `app/ui/tabs/` and
   registering it in `PenroseMainWindow`.
8. Update the phase document in `docs/` and the README feature list.
9. Run the checks below.

## Checks

```powershell
ruff check app tests
python -m compileall -q app alembic tests tools
python -m pytest -q
```

The full suite is slow (roughly 12–15 minutes) because it starts real loopback
HTTP servers. Run the affected phase files first and the full suite before
reporting.

## Verification status

- SQLite is exercised by the test suite and a migration round trip
  (`upgrade head` → `downgrade` → `upgrade head`).
- PostgreSQL support is implemented and covered by configuration/unit tests, but
  a live PostgreSQL round trip is **not** claimed here; the CI matrix is the
  place to record it.
- Physical-device and instrument paths report explicit `not_run`/`unavailable`
  states. No physical validation is claimed without stored evidence.
