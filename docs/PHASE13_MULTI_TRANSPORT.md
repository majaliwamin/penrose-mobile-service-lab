# Multi-transport device connectivity

This increment extends the Phase 8 diagnostics gateway with explicit, audited
connectivity controls. It does not introduce a second application or change the
application version/Alembic head (`0.11.0-rc1`, `007_hardening`).

## Transports

| Transport | Behaviour |
| --- | --- |
| USB ADB | `adb devices -l` is parsed into one endpoint per authorized, unauthorized, offline, recovery or sideload device. Multiple ports/hubs/cables remain distinct endpoints. |
| USB Fastboot | `fastboot devices` is parsed into separate fastboot endpoints. No partition writes or flashing are exposed. |
| Wi-Fi ADB | Explicit `adb connect`, `adb disconnect`, `adb tcpip` and Android 11+ `adb pair`. Actions are technician-initiated only. |
| mDNS ADB | `adb mdns services` runs only when Scan mDNS is selected. Advertised pairing/connect services are shown as unconfirmed endpoints. |
| Bluetooth | Status comes from the backend capability assessment. It is currently `unsupported` because stock ADB/Fastboot provide no Bluetooth diagnostic transport; none is simulated. |

Cable brands and models are never claimed. “Multiple cables” means multiple
simultaneous, independently enumerated USB endpoints, not a cable whitelist.

## Safety and security

- No automatic connection, pairing, flashing, reboot, partition write or device modification.
- `CommandRunner` still uses argument arrays and `shell=False`; all new ADB actions pass a separate narrow allowlist in `app/services/diagnostics/adapters.py`.
- Endpoints, ports and serials are strictly validated before an allowlisted command is accepted.
- Pairing codes are six digits, supplied on stdin, masked immediately, and excluded from arguments, logs, audit details, database records, API responses and reports.
- Rate limiting is applied per actor/action/target; blocked actions are appended to the audit chain.
- Existing RBAC permissions are reused: `diagnostics.view` for reads, `diagnostics.run` for discovery/connect/mdns/pair/tcpip/disconnect, `settings.write` for settings, and `audit.view` for the connectivity audit feed.
- Every discovery, mDNS, connect, disconnect, tcpip, pair, settings and blocked event is appended to the Phase 11 SHA-256 hash-chained `security_audit_events` table. No schema migration is required.

## API

Reads: `GET /api/connectivity`, `/transports`, `/devices`, `/settings`,
`/usb`, `/toolchain`, `/audit`.

Actions: `POST /api/connectivity/refresh`, `/mdns`, `/connect`, `/disconnect`,
`/tcpip`, `/pair`, `/settings`.

All endpoints bind to loopback by default and accept session tokens through
`X-Session-Token` or `Authorization: Bearer`. Request-body `role` values are
ignored after local user bootstrap.

## Toolchain diagnostics

The **Toolchain diagnostics** panel in the Connectivity tab reports, for both
`adb` and `fastboot`, the configured override, resolved path, resolution source
and the first bounded version line (`adb version` / `fastboot --version`). It
never runs a device command and never uses a shell. The same data is available
from `GET /api/connectivity/toolchain`
and in the `/api/connectivity` snapshot under `toolchain`.

Resolution precedence is:

1. Connectivity settings `adb_path` / `fastboot_path`, or
   `PENROSE_CONNECT_ADB_PATH` / `PENROSE_CONNECT_FASTBOOT_PATH`.
2. Legacy `ADB_PATH` / `FASTBOOT_PATH`.
3. An explicit file path passed as the executable name (tests/bundled layouts).
4. `PATH` (including `.exe` on Windows).

A configured path is authoritative. If the file is missing, the tool is reported
`unavailable` with `configured path is not a file`; it does not silently fall
back to `PATH`. Tool paths set in the UI are process-local and audited with
`connectivity.settings` events; they also apply to the diagnostics gateway while
the process runs.

## USB detection check

The **USB detection check** panel runs `adb devices -l` and `fastboot devices`
on demand, and also runs once when the Connectivity tab refreshes. On Windows it
also performs a read-only Plug-and-Play query through a fixed PowerShell command
(`Get-PnpDevice -PresentOnly`) to identify likely Android/phone devices even
when ADB does not yet see them. The PnP query is bounded by a timeout, uses
`shell=False`, accepts no user-supplied command text, masks device instance IDs,
and never installs or changes drivers. It reports whether Windows sees a likely
phone while ADB/Fastboot do not, helping distinguish a USB/driver problem from
an ADB authorisation problem.

The check reports a stable ADB summary (`no_devices`, `unauthorized`,
`offline`, `permission_denied`, `ready`, `recovery`, `sideload`,
`fastboot_mode`, `mixed` or `error`), redacted PnP/ADB/Fastboot evidence and
concrete next steps. It does not connect, pair, flash or modify a device;
identifiers are masked before display and the endpoint is
`GET /api/connectivity/usb` with `diagnostics.view`.

When this PC sees no Android device, the dashboard also says so instead of
showing stale device metrics. The usual Windows causes are a charge-only cable,
MTP/PTP rather than File Transfer mode, locked screen with an unaccepted USB
debugging prompt, a missing OEM ADB driver, or a phone attached to a different
computer than the one running `127.0.0.1:8765`.

## Windows and network notes

- Same-network reachability is required for Wi-Fi ADB. Guest Wi-Fi, client isolation, MiFi routing and local firewall rules can block it; failures are reported explicitly.
- mDNS support depends on the installed ADB version; older versions return `unsupported`.
- No Bluetooth adapter is required or queried.

## Known gaps

- No physical Android device, Wi-Fi target or Bluetooth adapter was available for hardware validation; automated coverage uses mocks.
- Fastboot over Wi-Fi/Bluetooth and ADB over Bluetooth remain unsupported by stock tooling.
- Connectivity settings are process-local and intentionally reset on restart; they are audited but not persisted.
- mDNS service names are not correlated to a physical device identity until a connection is explicitly attempted.
