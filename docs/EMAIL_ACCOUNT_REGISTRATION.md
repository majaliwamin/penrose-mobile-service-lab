# Verified email account registration

This flow creates an authenticated Penrose account only after the email address is verified. It is separate from the existing public contact/interest registration form.

## SMTP configuration

Configure the Identity Service process with environment variables; never commit credentials:

- `PENROSE_SMTP_HOST` and `PENROSE_SMTP_FROM` are required.
- `PENROSE_SMTP_PORT` defaults to `587`.
- `PENROSE_SMTP_USERNAME` and `PENROSE_SMTP_PASSWORD` are optional for relays that do not require authentication.
- `PENROSE_SMTP_STARTTLS` defaults to `true`. Set it to `false` only for an SSL/TLS SMTP endpoint (typically port 465).
- `PENROSE_SMTP_TIMEOUT` defaults to 10 seconds.

The Identity Service must be restarted after changing environment variables. Registration fails closed if delivery or the verification secret is not configured. Set `PENROSE_EMAIL_VERIFICATION_SECRET` to a stable random secret with at least 32 characters on every Identity Service instance. Generate one with `python -c "import secrets; print(secrets.token_urlsafe(48))"`. Keep it in the hosting provider's secret manager; never commit it or log it. The verification code is never returned by the API.

## API

Both routes are called by the API gateway using its service-to-service bearer token:

- `POST /v1/auth/register`: `{ "username", "email", "password", "display_name" }`
- `POST /v1/auth/verify-email`: `{ "email", "code" }`

A successful verification returns the new session token. New accounts receive the least-privileged `technician` role. Existing administrator accounts are untouched. Verification codes expire after 10 minutes and allow at most five attempts; only an HMAC-SHA-256 digest keyed by the server-side verification secret is stored. A fresh random salt, normalized email and key version are included in the authenticated message.

## Database

Apply Alembic through `010_verified_identity_emails` before starting the updated services. The tables are additive. Existing email interest registrations remain separate and are not converted into accounts.
