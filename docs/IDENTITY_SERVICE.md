# Running the Penrose Identity Service

The Identity Service is a separate Python process for authentication and session
operations. It currently wraps the existing Phase 11 security implementation
so the same password hashing, lockout, session invalidation, RBAC and audit
rules remain in force.

## Current scope

- Bootstrap the first administrator (only while no user exists).
- Authenticate an existing local account.
- Revoke a session.
- Resolve a session and return its effective permissions.
- Report health and versioned capabilities.

The current user model has no email-address field and the existing remote
registration table stores expressions of interest, not user accounts.
Consequently, this service explicitly reports email-account binding and
email-verification as not implemented. Do not treat a pending contact
registration as an authenticated account.

## Start locally

Install the project in the active Python environment:

```powershell
python -m pip install -e .
```

Generate a high-entropy service-to-service token and set it in the same
PowerShell session:

```powershell
$env:PENROSE_IDENTITY_SERVICE_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(48))"
python -m app.identity_service.cli --host 127.0.0.1 --port 8767
```

The token is required to call every endpoint and is never printed by the
service. The process rejects non-loopback bind addresses. Keep the token in a
secret manager for managed environments; never commit it or place it in
browser JavaScript.

The process uses the configured `PENROSE_DATABASE_URL` (or the existing local
SQLite default) so it can operate alongside the current API during migration.
This is an intentional compatibility stage: the existing API still uses the
in-process security facade, and the two processes currently share the existing
database. The next integration stage must route gateway authentication through
this API and then move identity-owned tables behind a service-owned persistence
boundary with a migration and rollback plan.

## Version 1 endpoints

All requests require `Authorization: Bearer <service-token>`.

| Method | Path | Purpose |
|---|---|---|
| GET | `/health` | Process health |
| GET | `/v1/auth/status` | Bootstrap/configuration status |
| GET | `/v1/identity/capabilities` | Supported operations and explicit email limitations |
| POST | `/v1/auth/bootstrap` | Create first administrator |
| POST | `/v1/auth/login` | Authenticate username and password |
| POST | `/v1/auth/logout` | Revoke a session |
| POST | `/v1/auth/resolve` | Resolve session identity |
| POST | `/v1/auth/permissions` | Resolve identity and permissions |

Example login request:

```powershell
$headers = @{ Authorization = "Bearer $env:PENROSE_IDENTITY_SERVICE_TOKEN" }
$body = @{ username = "admin"; password = "replace-with-secret" } | ConvertTo-Json
Invoke-RestMethod -Method Post -Uri http://127.0.0.1:8767/v1/auth/login -Headers $headers -ContentType "application/json" -Body $body
```

Session tokens are returned only to the trusted caller. Do not expose this
service token or session token to logs, URLs, browser storage without the
existing client security controls, or support bundles.
