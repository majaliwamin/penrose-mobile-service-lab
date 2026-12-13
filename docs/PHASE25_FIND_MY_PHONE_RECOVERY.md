# Phase 25 — Find My Phone Recovery Module

## Goal

Add a first-class **Find My Phone** module to Penrose Mobile Service Lab. The initial validation device is the owner's Samsung Galaxy M13. The laptop runs Penrose; the phone does not need a Penrose companion APK for the primary recovery path.

The module must use the phone owner's own, explicitly authorized platform accounts. It must not enable covert tracking, bypass Android protections, or request account passwords inside Penrose. IMEI registration is added separately under Phase 27 with verified ownership and keyed-digest safeguards.

## Verified provider constraints

- Samsung documents browser-based recovery through Samsung Find at https://samsungfind.samsung.com and SmartThings Find at https://smartthingsfind.samsung.com. Its support material says Galaxy phones can be located from a browser when the phone has a Samsung account and the relevant lost-device controls are enabled. If the phone is off, only its last known location may be available. Samsung documents a Track location action that requests updates at 15-minute intervals.
- Google Find Hub is available through https://android.com/find. Google does not document a public third-party API/SDK for an unrelated desktop app to retrieve Find Hub device coordinates.
- Samsung's public SmartThings APIs are for supported SmartThings devices and services; the public documentation inspected does not expose the Galaxy phone's Samsung Find location as a documented device-location endpoint.
- Do not use reverse-engineered private Samsung endpoints, browser-cookie extraction, credential scraping, or undocumented Google endpoints. They are not a stable or acceptable production integration.

## Architecture decision

The feature belongs inside the existing Penrose application as a bounded module (UI, route/service, tests and documentation). It is not a separate product.

### Provider-backed recovery (no Penrose APK on the phone)

1. Penrose presents a Recovery Hub with clearly identified Samsung Find, SmartThings Find and Google Find Hub launch actions.
2. The owner authenticates directly with the provider in the provider's own official page. Penrose must never collect or store provider passwords, session cookies or MFA codes.
3. The provider's own page performs device lookup and location display. Until a documented provider API becomes available, Penrose must not claim to ingest provider coordinates or display them as its own live map result.
4. Penrose displays setup guidance, provider status notes entered/confirmed by the owner, and the last successful local check timestamp. It distinguishes live provider location from last-known/offline location.

### Optional Penrose-owned reporting (separate capability)

An optional, explicitly installed Android agent may report GPS while installed and authorized. It is supplementary only and must never be described as surviving uninstall, factory reset, force-stop, loss of permissions, or loss of connectivity.

## Samsung Galaxy M13 readiness checklist

On the phone, the owner should verify:
- A Samsung account is signed in.
- Settings > Security and privacy > Lost device protection (wording may vary) has **Allow this phone to be found**, **Send last location**, and **Offline finding** enabled where available.
- The phone is online for current location updates; offline finding and last-location behavior are provider-controlled.
- Google account and Find Hub are enabled as an independent recovery path.

## Security and safety requirements

- Require an authenticated Penrose user to open the module.
- External provider authentication remains on the provider's official origin.
- No storage of Samsung/Google credentials, cookies, refresh tokens or MFA codes.
- No hidden tracking, location collection from another person's device, or bypass of device-owner consent.
- No destructive remote action (erase, lock) in the first release.
- Record module launch/check events without recording coordinates or secrets.
- Clearly label provider-reported live, provider-reported last-known, and unavailable states.

## Initial acceptance criteria

- A Find My Phone entry appears within Penrose's existing navigation.
- Samsung Find, SmartThings Find and Google Find Hub launch their official HTTPS destinations.
- Setup instructions are tailored to the Galaxy M13 without assuming a specific One UI version.
- The module explicitly explains that direct coordinate import is unavailable until a provider supplies a supported API.
- Existing authentication, dashboard, database and Android screen-capture agent remain unchanged.
- Tests verify authenticated access, provider URL allowlisting, and that no provider credentials or location payloads are persisted.

## Deferred work

Direct provider-coordinate ingestion is deferred unless Samsung or Google publishes a supported API or grants a documented partner integration. A Penrose Android reporting agent remains optional and cannot meet the app-removed requirement.
