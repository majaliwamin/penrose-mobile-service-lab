# Phase 26 - Remote email registration (SQLite and PostgreSQL)

## Goal

Store email addresses submitted by remote clients so an operator can follow up,
without turning the service lab into an account system. The same code path must
work on the default SQLite workspace and on PostgreSQL.

## Backend selection

SQLite remains the zero-configuration default. No environment variable is
needed for a normal local install.

PostgreSQL is opt-in through a single environment variable:

```powershell
pip install -e ".[postgres]"
$env:PENROSE_DATABASE_URL = "postgresql://penrose:secret@db-host:5432/penrose"
python -m alembic upgrade head
penrose-api
```

- `PENROSE_DATABASE_URL` accepts any SQLAlchemy URL. Bare `postgres://` and
  `postgresql://` are rewritten to `postgresql+psycopg://` (psycopg 3).
- An explicit SQLite path passed by a caller or CLI flag still selects that
  SQLite file, so tests, backups and single-workspace tools keep working.
- SQLite pragmas (`foreign_keys`, WAL) are only applied to SQLite connections.
  PostgreSQL engines use `pool_pre_ping=True`.
- Alembic reads the same configuration through `app.core.config.database_url()`
  when `alembic.ini` does not pin a URL.

| Item | SQLite default | PostgreSQL |
| --- | --- | --- |
| Configuration | none | `PENROSE_DATABASE_URL` |
| Driver | stdlib `sqlite3` | `psycopg` 3 (`.[postgres]`) |
| Schema creation | `create_all(checkfirst)` / Alembic | Alembic (`009_email_registrations`) |
| Registration table | `email_registrations` | `email_registrations` |

## Schema: `email_registrations`

| Column | Purpose |
| --- | --- |
| `id` | Integer primary key |
| `email` | Normalised address, unique |
| `email_domain` | Lower-cased domain, indexed for reporting |
| `status` | `pending`, `verified` or `archived` |
| `source` | `remote`, `web`, `api`, `desktop` or `import` |
| `consent` | Explicit consent flag (must be true to store) |
| `client_hash` | Truncated SHA-256 digest of client fingerprint |
| `created_at`, `updated_at` | Timestamps |
| `verified_at` | Set when an administrator verifies the address |
| `notes_redacted` | Optional operator note, redacted before storage |

A registration is **not** an account. It has no password, token, role or
session and is stored in a table separate from `security_users`.

## API

| Method | Path | Access | Behaviour |
| --- | --- | --- | --- |
| `POST` | `/api/registrations` | Public | Validate, require consent, store or refresh. Returns `202 Accepted`. |
| `GET` | `/api/registrations` | `user.manage` | List registrations with filters `status`, `domain`, `limit`; includes stats. |
| `GET` | `/api/registrations/stats` | `user.manage` | Totals by status and top domains. |
| `GET` | `/api/registrations/capabilities` | Public | Service/backend capability summary. |
| `POST` | `/api/registrations/{id}/verify` | `user.manage` | Mark verified and stamp `verified_at`. |
| `POST` | `/api/registrations/{id}/archive` | `user.manage` | Mark archived. |

The public submission response is identical for a new address and a duplicate
(`202 {"status": "accepted", ...}`) so the endpoint cannot be used to enumerate
registered addresses. Registration listing and moderation are administrator-only
(`user.manage`). Before the first user is bootstrapped, the existing local legacy
mode requires an administrator role; once users exist, a valid session token is
required.

### Example

```powershell
curl.exe -s -X POST http://127.0.0.1:8765/api/registrations `
  -H "Content-Type: application/json" `
  -d '{"email":"tech@example.com","consent":true,"source":"web"}'
```

## Privacy rules

- Raw client IP addresses and user agents are never stored. The service keeps a
  32-character SHA-256 digest only.
- Operator notes pass through the existing diagnostics redaction rules, so email
  addresses and other identifiers become `[EMAIL_REDACTED]`.
- Audit entries record the registration id and outcome, not the address.
- Rate limiting is per client digest (8 submissions per 10 minutes by default,
  configurable on `RegistrationService`). The counter is in memory, so a server
  restart resets it; it is an abuse brake, not a quota.

## Verification performed

- SQLite: table creation, idempotent submission, verification, archival, stats,
  migration `009_email_registrations`, and the HTTP flow are covered by
  `tests/test_email_registration.py` (27 tests).
- Full suite: **423 passed, 1 skipped** in 12m19s. The registration module was
  re-run after the final edits and remained green.
- Migration round trip: `upgrade head` → `downgrade 005_phase11` → `upgrade head`
  ends at `009_email_registrations (head)` on SQLite.
- PostgreSQL: the model, migration and service use only SQLAlchemy Core/ORM
  constructs and the `psycopg` URL rewrite is unit-tested. A live PostgreSQL
  server was **not** available in this environment (no `psql` or Docker), so no
  live PostgreSQL round-trip is claimed here.
