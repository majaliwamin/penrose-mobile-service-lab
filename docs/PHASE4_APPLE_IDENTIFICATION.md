# Phase 4 — Apple Device Identification

## Implemented
- Read-only iPhone/iPad enumeration through libimobiledevice.
- Requires the workstation tool to be installed and a device already trusted by that workstation.
- Reads only an allowlist of product metadata: product type, OS/build version, product name, hardware model, CPU architecture and device class.
- Maps a curated set of Apple product identifiers to marketing models; unknown identifiers remain unknown.
- Redacts the UDID from all returned records.
- Bounded enumeration, output lengths and command timeouts.
- No pairing, trust reset, backup, activation, file browsing, restore, recovery or DFU operation.

## API/service integration
The connectivity workspace exposes a dedicated Apple diagnostics read endpoint. This is additive; Android USB/ADB/Fastboot discovery remains unchanged.

## Endpoint\n\nThe read-only API endpoint is `GET /api/connectivity/apple`; it requires the existing connectivity view permission.\n\n## Limitations
- Requires libimobiledevice binaries (idevice_id and ideviceinfo) on PATH or explicitly configured in the workstation environment.
- Existing trust relationship is required; this provider never creates one.
- Recovery/DFU mode identification and exhaustive iPhone/iPad model mapping are not included.
- Physical Windows validation with an iPhone/iPad is still required.
