# Browser-only QR HTTPS tunnel gateway

The browser-only pairing flow can be exposed through an HTTPS tunnel without
publishing the full Penrose workstation API. The gateway in
`scripts/browser_pairing_gateway.py` binds only to `127.0.0.1:8766` and
forwards exactly:

- `GET /mobile-connect`
- `POST /api/remote/browser/redeem`
- `POST /api/remote/browser/profile`
- `POST /api/find-my-phone/agent/pair`
- `POST /api/find-my-phone/agent/heartbeat` (Bearer token required)
- `POST /api/find-my-phone/agent/location` (Bearer token required)

Every other route, method, query string and oversized/non-JSON POST is denied.
The gateway forwards the agent Bearer token only to the two authenticated
location routes. It forwards a validated Cloudflare client IP to the one-time
pairing route so pairing attempts can be rate-limited per source.
The gateway does not forward cookies, authorization headers, arbitrary headers,
or client-supplied upstream destinations. Request logging is disabled so the
one-time QR token is not written to gateway logs. The normal workstation API
must remain on loopback at `127.0.0.1:8765`.

## Deployment boundary

The Windows convenience launcher starts the gateway, creates a temporary
Cloudflare Quick Tunnel to `http://127.0.0.1:8766`, captures its HTTPS URL,
sets `PENROSE_WORKSTATION_URL`, enables the Phase 24 feature flag, and starts
the API on loopback in the same window:

```powershell
.\\scripts\\launch_browser_pairing_tunnel.ps1
```

It requires Python, the project dependencies and the official `cloudflared`
executable already installed and available on PATH. The launcher does not
download or install third-party executables. Keep its window open while pairing;
Ctrl+C stops the API, gateway and tunnel. Each Quick Tunnel URL is temporary,
so generate a fresh QR code after restarting the launcher.

The gateway is only a transport boundary. Browser pairing still requires an
authenticated technician to create the pairing session and explicit consent
from the phone owner. The browser token remains one-time and separate from
Android-agent credentials.

This gateway does **not** expose ADB, device control, remote input, screen
streams, evidence files, repair workflows, account/device listing, authentication
administration, or the rest of the Penrose UI. The Find My Phone agent routes
accept only their narrow JSON payloads and bearer credential; they do not grant
access to workstation APIs. It does not turn browser pairing into Android
hardware identification or live mirroring.

## Validation

`tests/test_browser_pairing_gateway.py` checks that unlisted paths/methods
are denied and that browser POSTs must be bounded JSON. A successful automated
test does not establish that a cloud tunnel is installed, running, or reachable
from a physical handset.
