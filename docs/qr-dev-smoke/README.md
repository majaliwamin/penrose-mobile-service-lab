# QR development access browser smoke test

Date: 2026-12-17 (local machine time).

This folder contains real screenshots captured from the in-app Chromium browser
while the API server was running locally. No screenshot is a mock or generated
image.

## Runtime under test

- Server: `python -m app.api.server --host 0.0.0.0 --port 8765`
- URL used by the browser: `http://192.168.1.201:8765` (LAN IP of this machine)
- Flags: `PENROSE_DEPLOYMENT_MODE=development`,
  `PENROSE_QR_DEV_ACCESS=1`, `PENROSE_PHASE24_REMOTE_WORKSTATION=1`
- `PENROSE_IDENTITY_SERVICE_URL` / `PENROSE_IDENTITY_SERVICE_TOKEN` were cleared
  for this process, because an external identity service intentionally disables
  the local development fallback.
- A stale `penrose_session_token` value
  (`stale-token-from-previous-session`) was deliberately left in local/session
  storage to reproduce the reported browser state.
- No physical Android handset was connected. QR confirmations were performed in
  a second browser tab using the phone-facing connect page.

## Observed browser results

1. **No-login workstation load.** `/remote-workstation` loaded with the stale
   browser token still present. `GET /api/remote/status`,
   `GET /api/remote/devices` and `GET /api/remote/evidence?limit=20` each
   returned **200**. Browser console: **no errors**. The earlier 403s and
   `/favicon.ico` 404 were not reproduced. The UI showed "Feature enabled" and
   "No adb device is available."
2. **QR generation.** Clicking **Connect with QR** produced a server-rendered
   SVG QR code, a 180-second countdown and a one-time connect URL of the form
   `http://192.168.1.201:8765/remote/connect/<attempt_id>?t=[redacted]`.
   The fallback text showed the attempt id without exposing the token.
3. **QR expiry.** The first QR was deliberately allowed to expire; the
   phone-facing page then reported "This QR code expired. Ask the technician to
   generate a new one."
4. **Phone confirmation and connection state.** A fresh QR was opened in a
   second tab and showed "Ready to confirm". After clicking **Confirm
   connection request**, the phone page showed "Confirmed. Waiting for the
   workstation to detect the authorized device and open the session..." and the
   workstation showed "QR scanned. Connecting to the authorized device...".
   Because no authorized ADB device was connected, the workstation then
   reported `no_authorized_device` and "No remote session." The phone page for
   that consumed attempt reported "Connection failed: no_authorized_device."
5. **Regeneration invalidation.** Regenerating changed the attempt id. A phone
   tab left open on the previous pending attempt reported "This QR code was
   cancelled. Ask the technician to generate a new one." after reload.
6. **Cancellation.** Clicking **Cancel** on the workstation set the UI status
   to "QR code cancelled."
7. **Hardware Intelligence.** `/hardware` loaded without login, with the stale
   token still present. `GET /api/hardware/catalogue` and
   `GET /api/connectivity/devices` returned **200**. The page showed
   "No connected device identity is currently available." Browser console:
   **no errors**.
8. **Scoped access.** With a real administrator user configured in the smoke
   database, no-token and stale-token `POST /api/remote/qr` requests still
   returned **201**, while `/api/admin/capabilities`,
   `/api/admin/users`, `/api/dashboard` and `/api/pilot/capabilities` returned
   **403**. Before any user existed, `/api/dashboard` was readable through the
   pre-existing legacy-local bootstrap; that read is not granted by the QR
   development fallback and becomes 403 as soon as a real user exists.

No QR token value is reproduced in this report; connect URLs are shown with
`t=[redacted]`.

## Screenshots

| File | What it shows |
| --- | --- |
| `01-remote-workstation-no-login-qr.png` | Workstation loaded without login, QR generated, countdown and SVG code |
| `02-phone-connect-ready.png` | Phone connect page ready to confirm |
| `03-phone-qr-expired.png` | Expired QR confirmation page |
| `04-phone-connect-ready-fresh.png` | Fresh QR ready to confirm after regeneration |
| `05-phone-confirmed.png` | Phone confirmation accepted |
| `06-workstation-qr-scanned-connecting.png` | Workstation state after phone confirmation |
| `07-regenerate-new-qr.png` | Regenerated QR with a new attempt id |
| `08-phone-regenerated-qr-cancelled.png` | Previous pending QR invalidated by regeneration |
| `09-phone-old-connection-failed.png` | Consumed attempt reporting `no_authorized_device` |
| `10-workstation-qr-cancelled.png` | Workstation status after Cancel |
| `11-hardware-intelligence-no-login.png` | Hardware Intelligence loaded without login |

## Not verified here

- Physical Android QR scan, ADB pairing/authorization, on-device agent capture
  and a real remote session were not verified: no handset/emulator was connected.
- Live PostgreSQL and full Qt-runtime verification were not performed.
