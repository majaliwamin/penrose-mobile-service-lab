# Restricted HTTPS gateway for QR pairing and Find My Phone

The gateway in \`scripts/browser_pairing_gateway.py\` binds only to
\`127.0.0.1:8766\`. The main Penrose API remains on
\`127.0.0.1:8765\`. The gateway forwards exactly these routes:

- \`GET /mobile-connect\`
- \`POST /api/remote/browser/redeem\`
- \`POST /api/remote/browser/profile\`
- \`POST /api/find-my-phone/agent/pair\`
- \`POST /api/find-my-phone/agent/heartbeat\` (Bearer token required)
- \`POST /api/find-my-phone/agent/location\` (Bearer token required)

All other routes and methods are denied. Query strings, transfer-encoded
requests, non-JSON bodies, non-object JSON and bodies larger than 16 KiB are
rejected. The gateway forwards the Authorization header only for the two
authenticated Find My Phone location routes. It forwards a syntactically
validated Cloudflare client IP only to the one-time pairing endpoint so
attempt limits can be scoped per source. It does not forward cookies, arbitrary
headers, account-management requests, ADB, repair APIs, screen streams or
administration routes. Request logging is disabled to avoid writing pairing
codes, bearer tokens or browser-submitted data to gateway logs.

## Windows launcher

The convenience launcher starts the gateway, creates a temporary Cloudflare
Quick Tunnel to the gateway (never to the full API), captures its HTTPS URL,
sets \`PENROSE_WORKSTATION_URL\`, enables the Phase 24 feature flag, and starts
the API on loopback:

\`\`\`powershell
.\\scripts\\launch_browser_pairing_tunnel.ps1
\`\`\`

It requires Python, project dependencies and the official \`cloudflared\`
executable already installed and available on PATH. It does not download or
install third-party executables. Keep the window open while pairing. Ctrl+C
stops the API, gateway and tunnel. Quick Tunnel hostnames are temporary; create
a fresh QR code after restarting the launcher. For an already paired Find My Phone agent, enter the new HTTPS URL in the Android app and use **Save HTTPS server URL and reconnect**; the existing paired token is retained.

## Browser-only QR pairing

An authenticated technician creates the browser pairing session. The phone
owner opens the QR link in the phone's existing browser and explicitly accepts
the disclosure. Browser pairing uses a short-lived, single-use browser token
that is separate from Android-agent credentials. Browser metadata is not
Android hardware identity and does not grant ADB, screen capture, remote input
or motherboard diagnostics.

## Find My Phone

Find My Phone has a separate flow. The signed-in owner registers a device in
Penrose and receives an eight-digit, ten-minute pairing code. The Android
Penrose agent uses the temporary HTTPS tunnel URL and code to pair. Pairing
attempts are limited to ten per source per ten-minute window. The agent then
requests Android location permission and runs a visible location foreground
service. Heartbeats and location updates use a separate Bearer token. The agent
rejects non-HTTPS URLs and does not follow redirects. Removing the device
revokes the token and deletes its stored location history.

The HTTPS gateway exposes only the three narrow Find My Phone agent endpoints
and the single-use Android Agent QR redemption endpoint needed by those flows.
After redemption, screen capture uses the separately pinned TLS stream listener
on the workstation's local network; it is not relayed through the temporary
Cloudflare tunnel. Both devices must be able to reach that local listener. It does not expose the owner dashboard, device listing, authentication,
ADB or other workstation APIs.

## Screen viewing and hardware evidence

The Penrose workstation screen panel uses ADB screenshot capture and refreshes
approximately once per second inside the Penrose page. It does not launch a
separate scrcpy executable. View-only is the default; touch, keyboard and text
input require an explicit session toggle. A smoother video transport remains a
separate engineering milestone. Hardware catalogue entries and PCB component
locations remain unavailable until exact model/variant/board-revision evidence
has been independently verified; no Galaxy M13 board diagram is fabricated.

## Validation boundary

Automated tests cover gateway allowlisting, bearer forwarding, pairing
attempt limits, device-token revocation and location validation. They do not
prove that Cloudflare Tunnel is installed on the user's PC, that a real phone
can reach the temporary hostname, or that the Samsung Galaxy M13 has completed
physical pairing. Those require the local workstation and handset.
