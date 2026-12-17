# Browser-only QR HTTPS tunnel gateway

The browser-only pairing flow can be exposed through an HTTPS tunnel without
publishing the full Penrose workstation API. The gateway in
`scripts/browser_pairing_gateway.py` binds only to `127.0.0.1:8766` and
forwards exactly:

- `GET /mobile-connect`
- `POST /api/remote/browser/redeem`
- `POST /api/remote/browser/profile`

Every other route, method, query string and oversized/non-JSON POST is denied.
The gateway does not forward cookies, authorization headers, arbitrary headers,
or client-supplied upstream destinations. Request logging is disabled so the
one-time QR token is not written to gateway logs. The normal workstation API
must remain on loopback at `127.0.0.1:8765`.

## Deployment boundary

Use a trusted HTTPS tunnel whose origin is
`http://127.0.0.1:8766`, **not** the main API port 8765. The public QR origin
must be set as `PENROSE_WORKSTATION_URL=https://<your-tunnel-hostname>`
when the main API starts, so QR codes point to the HTTPS tunnel. Quick-tunnel
hostnames can change; if the hostname changes, restart the API with the new
value and generate a fresh QR code.

The gateway is only a transport boundary. Browser pairing still requires an
authenticated technician to create the pairing session and explicit consent
from the phone owner. The browser token remains one-time and separate from
Android-agent credentials.

This gateway does **not** expose ADB, device control, remote input, screen
streams, evidence files, repair workflows, authentication administration,
or the rest of the Penrose UI. It does not turn browser pairing into Android
hardware identification or live mirroring.

## Validation

`tests/test_browser_pairing_gateway.py` checks that unlisted paths/methods
are denied and that browser POSTs must be bounded JSON. A successful automated
test does not establish that a cloud tunnel is installed, running, or reachable
from a physical handset.
