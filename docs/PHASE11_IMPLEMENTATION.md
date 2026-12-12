# Phase 11 — Security Hardening, RBAC, Local Administration and Auditable Backup/Restore

## Scope and safety boundary

Phase 11 is additive on top of Phases 1–10. It reuses the existing SQLite
database, diagnostic/repair/quality services, reporting helpers, redaction and
loopback JSON API. It does not recreate earlier work, revisit bypass analysis,
add iPhone support, or perform any device modification. The security facade
reports `device_modification: disabled` and `imei_tracking: not_implemented`.

There is no carrier lookup, network location lookup, IMEI tracking, passive
collection, stealth mode or background surveillance. No new data about the
device user is collected. Secrets are stored as environment-variable
*references* only, never as values. Raw passwords and raw session tokens are
never persisted, logged, exported or written to audit events.

## Version and persistence

Version is `0.11.0-rc1` in `app/__init__.py` and `pyproject.toml`. Later additive
migrations keep the current head at `007_hardening` without altering Phase 11
behavior.

`app/models/security.py` and `alembic/versions/005_phase11_security.py` add only
new tables after `004_phase10`, with guarded `CREATE TABLE IF NOT EXISTS` and
index creation:

- `security_users` — redacted display name, canonical role, Argon2id password
  hash (legacy PBKDF2 hashes are upgraded on successful login), lockout counters
  and timestamps. No plaintext password column.
- `auth_sessions` — SHA-256 token hash, user FK, expiry and invalidation time.
  No raw token column.
- `role_permissions` — seeded role/permission pairs (editable by an admin).
- `security_audit_events` — append-only SHA-256 hash chain, separate from the
  Phase 10 `QualityAuditEvent` chain.
- `app_settings` — non-secret values plus secret *references*; reads mask
  secret values as `[MASKED]`.
- `backup_records` — package path, manifest JSON, manifest SHA-256, version and
  redacted label/notes.

`init_db()` remains `create_all(checkfirst=True)`. Alembic downgrade from
`005_phase11` removes only the Phase 11 tables. `dispose_engines(path)` closes
cached SQLAlchemy engines before Windows file replacement during restore.

## New services

| File | Responsibility |
| --- | --- |
| `app/services/security/admin_audit_service.py` | Append-only hash chain, `record`, `annotate`, `list_events`, `verify_chain`. Sensitive-keyed details are scrubbed before JSON serialization. |
| `app/services/security/rbac_service.py` | Canonical roles, default permissions, `require`, permission editing, legacy role mapping. |
| `app/services/security/auth_service.py` | Argon2id password hashing (64 MiB memory, time cost 3, parallelism 4), transparent verification and login-time upgrade of legacy PBKDF2-HMAC-SHA256 hashes, session tokens stored as SHA-256 digests, login lockout, session resolve/logout, password change and session invalidation. |
| `app/services/security/user_admin_service.py` | User create/role/status/reset with last-active-administrator protection and audited changes. |
| `app/services/security/secure_settings_service.py` | Default settings, secret references, masked reads, redacted support bundles. |
| `app/services/security/backup_restore_service.py` | Online SQLite backup, manifest + per-file SHA-256, validation, explicit confirmation, pre-restore safety backup, engine disposal and atomic `os.replace`. |
| `app/services/security/deployment_readiness.py` | Windows-compatible local preflight checks (Python, SQLAlchemy, Alembic, optional PySide6, writable data dir, migration head, tool availability, repair opt-in). |
| `app/services/security/service.py` | `SecurityWorkspaceService` facade used by API, browser and desktop UI. |

`app/services/security/__init__.py` exports all services. Core services import
without PySide6.

## Authentication and session policy

- First run: `POST /api/auth/bootstrap` (or the Administration tab) creates the
  single local administrator and returns a session token. Bootstrap is allowed
  only while `security_users` is empty.
- Once any user exists, every protected route requires a valid `X-Session-Token`
  (also accepted via `Authorization: Bearer …` or an explicit `token` field).
  Request-body `role` and `actor` values are ignored; the session determines the
  identity.
- Before bootstrap, legacy Phase 10 role strings remain accepted for local
  installations and tests. Administrative routes set `legacy_enforce=True` and
  require `administrator` even in that mode, so an anonymous caller cannot read
  or change admin data.
- Credential policy: usernames are 3-30 characters by default (raise the
  ceiling with `PENROSE_MAX_USERNAME_LENGTH`). Passwords need at least 6
  characters by default and at least one letter/digit; raise the floor with
  `PENROSE_MIN_PASSWORD_LENGTH`. Hashing
  uses Argon2id (`argon2-cffi`; 64 MiB memory, time cost 3, parallelism 4). Existing PBKDF2-HMAC-SHA256 hashes are verified and upgraded after a successful login; no password reset is required.
- Session tokens are `secrets.token_urlsafe(32)`; only their SHA-256 digest is
  stored. Default TTL is 8 hours, configurable via `security.session_ttl_minutes`.
- Failed logins increment a persisted counter; after 5 failures the account is
  locked for 15 minutes (both configurable). Failures are audited without
  revealing whether a username exists.
- Logout, disable, password reset and password change invalidate sessions.
  Changing your own password invalidates all sessions for that user.

## Role-based access control

Canonical roles: `administrator`, `technician`, `qa_reviewer`, `qa_lead`,
`compliance`, `auditor`, `system`. Legacy values `admin`, `read-only` and
`readonly` map to `administrator` and `auditor` respectively.

Key permissions:

- `user.view`, `user.manage`, `settings.view`, `settings.write`
- `backup.view`, `backup.create`, `backup.validate`, `backup.restore`,
  `support.bundle`, `audit.view`
- `diagnostics.view/run`, `repair.view/workflow/modify`, `firmware.view/manage`
- `qa.view/review/signoff/defect/reopen/override/report`, `case.feedback`,
  `case.index`
- `compliance.export`, `analytics.view/drilldown`, `audit.view`

Administrators hold the full set. `technician` cannot manage users, settings or
backups. `qa_reviewer` cannot override; `qa_lead` can. Compliance exports and
analytics drill-down preserve the Phase 10 permission expectations. An
authenticated identity is translated into the Phase 10 role vocabulary via
`PHASE11_TO_PHASE10_ROLE` (`administrator`/`auditor` → `qa_lead`/`compliance`)
before calling Phase 10 services, so body roles cannot escalate privileges.

## Audit chain

Every security-sensitive action records: timestamp, actor, canonical role,
action, target type/id, outcome, evidence reference and redacted context.
Rows are chained with SHA-256 (`prev_hash` → `digest`) starting from a 64-zero
genesis. `verify_chain()` recomputes the chain and reports the first broken row.
Corrections are appended with `annotate()`; historical rows are never edited.
The shared redaction helpers plus a sensitive-key scrub prevent passwords,
tokens, IMEI-like values, emails, phone numbers and message content from being
stored in details.

## Secure settings and support bundle

Defaults cover session TTL, failed-attempt threshold, lockout duration,
`backup.include_reports`, mandatory `privacy.redaction_enabled`, and the
environment-variable names for ADB/Fastboot paths. Secret settings accept only
uppercase environment-variable names; values are read from the process
environment at use time and reported as `[MASKED]`. Redaction cannot be
disabled. Support bundles contain redacted settings, secret *status* (not
values), readiness output, the last 50 security audit events and a redacted log
tail, with an explicit privacy note.

## Backup and restore

- Create: SQLite online backup API into a timestamped staging directory, then
  optional redacted report directories, `config_metadata.json`, per-file
  SHA-256 `manifest.json` and manifest digest. The package is moved into place
  with `os.replace`. Nothing is written to a device.
- Validate: manifest checksum, path traversal check, per-file existence,
  SHA-256 and size. Failures are reported as issue lists.
- Restore: requires `backup.restore`, `confirm=true`, a passing validation, a
  pre-restore safety backup, engine disposal, then atomic replacement of the
  database and report artifacts. Without confirmation or with a failed
  validation, `live_data_modified` is `false` and no file is touched. Every
  attempt (including blocked and failed ones) is audited.

## API and UI

- JSON API adds `/api/security/capabilities`, `/api/auth/status|permissions|
  bootstrap|login|logout|password`, `/api/admin/capabilities|users|roles|
  settings|secrets|health|audit|audit/verify|backups`, and POST routes for
  user/role/setting/support/backup/validate/restore. All are listed at `/`.
  `GET /api/auth/permissions` returns the caller's canonical role and effective
  permission list so the UI can mirror server-side enforcement. `PermissionError`
  maps to HTTP 403; validation errors map to HTTP 400.
- Browser workspace: new **Administration** tab with bootstrap/sign-in/session,
  a current-identity/role indicator, users, roles/permissions, settings/secret
  status, readiness, backups/restore with explicit checkbox confirmation,
  support bundle and audit verification. Buttons carry `data-permission` values
  and are disabled unless the caller's effective permissions allow the action;
  server-side checks remain authoritative. Expired/revoked sessions clear the
  stored token and prompt the user to sign in again. The session token is kept
  in `sessionStorage` and attached as `X-Session-Token`; it is never displayed.
- Desktop workspace: new **Administration** tab with sub-tabs for Session,
  Users & Roles, Settings & Health, Backups and Audit. The token is held in
  memory only; service calls run on a worker thread, matching the Phase 10
  pattern. The same effective-permission list enables/disables admin actions
  and the identity view shows the signed-in actor and role.
- Startup preflight: `python -m app.api.server` runs the deployment checks
  before binding. Blocking checks (for example an unwritable data directory)
  print actionable detail and exit with status `2`; warnings and informational
  checks are logged without blocking startup.
- Backup checks free disk space before staging and raises an explicit
  `insufficient disk space` error, audits the failure, and never touches live
  data.

## Validation on Windows

```powershell
python -m ruff check .
python -m pytest -q
python -m compileall -q app alembic tests tools
alembic upgrade head
alembic current
python -m app.api.server --host 127.0.0.1 --port 8765
```

Browser JavaScript is checked by extracting the `<script>` block and running
`node --check`. Desktop runtime needs the optional `PySide6` extra; when it is
absent the desktop module is compile/import checked only.

Manual browser check:

1. Start the server and open `http://127.0.0.1:8765/ui`.
2. Select **Administration**. On first run the bootstrap form is shown; create
   the local administrator with a strong password and store it securely.
3. Refresh administration. Create a technician, sign out, sign in as that
   technician and confirm admin actions are refused. Sign back in as admin.
4. Create a backup, validate it, deliberately attempt restore without the
   confirmation checkbox (blocked), then confirm restore. Check the audit list
   and hash-chain verification.
5. Export a redacted support bundle and confirm secrets/passwords are masked.

The JSON API index at `/` is available to non-browser clients; send the
bootstrap/login token in `X-Session-Token` on subsequent requests.

## Known limitations

- Local SHA-256 chaining is tamper-evident, not externally signed; a full
  database restore rolls the audit chain back to the backed-up snapshot, while
  a pre-restore safety backup retains the newer chain.
- Bootstrap has no external identity provider or recovery key; losing the
  administrator password requires restoring a pre-change backup (or deleting
  the database on an otherwise unused installation).
- Secret references rely on process environment variables; no OS keystore,
  Windows DPAPI or hardware-backed storage is used yet.
- Session storage is `sessionStorage` in the browser (per tab/session) and
  memory-only on desktop; there is no "remember me" or refresh-token flow.
- Permission edits take effect immediately; there is no approval workflow for
  role-policy changes beyond the administrator's authority and audit record.
- Hardware diagnostics, repair and Phase 10 records are unchanged; Phase 11
  does not re-run device analysis or verify historical evidence.
- The desktop tab requires the optional PySide6 dependency; it was not
  runtime-tested in an environment without that extra.
