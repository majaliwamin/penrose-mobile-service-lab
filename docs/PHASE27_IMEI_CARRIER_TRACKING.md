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
- A device owner can list their devices, report a device lost or stolen, and mark it recovered.
- An owner can prepare a carrier-assistance request linked to their own registered device.
- All device and request reads are scoped to the authenticated owner.

## Malawi operator integration status

The application exposes a carrier-capability endpoint and clearly reports both Malawi operators as requiring formal operator authorization. The Airtel Africa developer portal supports country-specific onboarding, but the public material reviewed does not establish that subscriber-location APIs are available for Malawi. Airtel Locate documentation found during implementation describes an Airtel India service and must not be treated as a Malawi API contract. TNM's public developer information describes API integration capabilities but does not publish a subscriber-location API contract.

- Airtel Africa developer portal: https://developers.airtel.africa/
- TNM developer contact listed in TNM's public app support information: developers@tnm.co.mw

No live location request is sent to either operator by this release. Do not configure generic API URLs or copy India-specific endpoints into the Malawi deployment. A provider adapter may be enabled only after the relevant Malawi operator supplies its approved API specification, credentials, consent process, service limits, and written authorization.

## Carrier request semantics

A request created by Penrose has status `prepared`. Penrose has **not** contacted Airtel or TNM. The owner must submit the prepared request through the carrier's official customer-care, fraud/lost-device, or law-enforcement channel. An operator must decide what information can lawfully be disclosed.

After an operator has been contacted through its authorized channel, an administrator can record the operator reference, a non-sensitive response summary, and the request lifecycle. The workflow requires `prepared → submitted_to_operator → response_received → closed`; it does not represent an automated carrier connection.

The application must not scrape carrier systems, impersonate a subscriber, intercept network traffic, or infer tower location from an IMEI. Direct carrier API integration requires a documented operator agreement, authentication method, purpose limitation, and legal/privacy review.

## Configuration

Set a unique secret in the deployment environment:

```text
PENROSE_DEVICE_ID_SECRET=<at-least-32-random-characters>
```

Use a stable secret across restarts and deployments sharing the same database. Do not commit it to Git or expose it in client-side code. If the secret is lost or rotated, existing IMEI digests cannot be recomputed from the masked values; plan a controlled re-registration process before rotation.

## API

- `GET /api/tracking/carriers` (operator integration capability and readiness)
- `GET /api/tracking/devices`
- `POST /api/tracking/devices`
- `POST /api/tracking/devices/{id}/status`
- `GET /api/tracking/carrier-requests`
- `POST /api/tracking/carrier-requests`
- `POST /api/tracking/carrier-requests/{id}/operator-update` (administrator-only workflow update after an out-of-band operator interaction)

Device and request endpoints require a valid Penrose session and a verified email binding. Carrier capability reads require a valid session. Operator lifecycle updates additionally require the existing `user.manage` permission.

## Deferred capabilities

- Device-side GPS check-ins and SIM-change reporting require a separately installed, explicitly authorized Android agent and cannot survive uninstall, reset, permission removal, or loss of connectivity.
- Carrier-side location lookup requires a formal Airtel Malawi/TNM integration. This cannot be replaced by IMEI entry in a web form.
- CEIR status checks or blacklisting require an authorized interface and must be implemented only after access terms are confirmed.
- No Samsung firmware, bootloader, Knox, or Android security changes are part of this work.
