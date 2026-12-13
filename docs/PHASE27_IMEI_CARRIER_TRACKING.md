# Phase 27 — IMEI Registry and Carrier-Assistance Workflow

## Scope

Phase 27 extends the existing Find My Phone page inside Penrose. It adds an authenticated, owner-bound IMEI registry and a carrier-assistance request record for Airtel Malawi, TNM, and other carriers.

This phase does **not** provide live carrier location or claim that an IMEI lookup locates a handset. Network-level location data is controlled by the mobile network operator and is only available through its authorized process.

## Implemented in this phase

- Device registration requires an authenticated Penrose session and an email verified against the account's `identity_emails` binding.
- A 15-digit IMEI is validated with its check digit.
- The full IMEI is never stored. Penrose stores a keyed HMAC digest for duplicate detection and the final four digits for the owner's device list.
- `PENROSE_DEVICE_ID_SECRET` must be configured with at least 32 characters. Without it, registration fails closed.
- Each registration records manufacturer, model, SIM slot, carrier, consent timestamp, and recovery status.
- A device owner can list their devices, report a device lost, and mark it recovered.
- An owner can prepare a carrier-assistance request linked to their own registered device.
- All device and request reads are scoped to the authenticated owner.

## Carrier request semantics

A request created by Penrose has status `prepared`. Penrose has **not** contacted Airtel or TNM. The owner must submit the prepared request through the carrier's official customer-care, fraud/lost-device, or law-enforcement channel. An operator must decide what information can lawfully be disclosed.

The application must not scrape carrier systems, impersonate a subscriber, intercept network traffic, or infer tower location from an IMEI. Direct carrier API integration requires a documented operator agreement, authentication method, purpose limitation, and legal/privacy review.

## Configuration

Set a unique secret in the deployment environment:

```text
PENROSE_DEVICE_ID_SECRET=<at-least-32-random-characters>
```

Use a stable secret across restarts and deployments sharing the same database. Do not commit it to Git or expose it in client-side code. If the secret is lost or rotated, existing IMEI digests cannot be recomputed from the masked values; plan a controlled re-registration process before rotation.

## API

- `GET /api/tracking/devices`
- `POST /api/tracking/devices`
- `POST /api/tracking/devices/{id}/status`
- `GET /api/tracking/carrier-requests`
- `POST /api/tracking/carrier-requests`

All endpoints require a valid Penrose session and a verified email binding.

## Deferred capabilities

- Device-side GPS check-ins and SIM-change reporting require a separately installed, explicitly authorized Android agent and cannot survive uninstall, reset, permission removal, or loss of connectivity.
- Carrier-side location lookup requires a formal Airtel Malawi/TNM integration. This cannot be replaced by IMEI entry in a web form.
- CEIR status checks or blacklisting require an authorized interface and must be implemented only after access terms are confirmed.
- No Samsung firmware, bootloader, Knox, or Android security changes are part of this work.
