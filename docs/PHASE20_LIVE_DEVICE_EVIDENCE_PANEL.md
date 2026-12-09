# Phase 20: live device identity evidence panel

## Summary
The Hardware Intelligence workspace now reads the existing `GET /api/connectivity/devices` endpoint and displays the detected manufacturer, model, variant and physical hardware revision fields for connected devices.

## Evidence and safety rules
- Reuses existing read-only connectivity discovery; this phase adds no device commands or discovery triggers.
- Uses the existing session token and `diagnostics.view` authorization enforced by the API.
- Displays a field as detected only when the connectivity service explicitly marks its status `detected`.
- Missing, inferred or otherwise unverified values are displayed as "Not independently detected".
- ADB/Fastboot boot revision hints are not promoted to physical PCB revision.
- Device identifiers are not rendered in the workspace panel.
- No motherboard image or component marker is enabled by this panel. Phase 19's exact physical revision and rights-cleared asset gate remains authoritative.

## Validation
The hardware workspace test checks that the live evidence panel calls the existing connectivity devices endpoint and preserves the physical-revision warning. Full CI runs on this pull request.
