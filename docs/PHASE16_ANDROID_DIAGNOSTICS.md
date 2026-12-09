# Phase 16 — Android device diagnostics and controlled operations

## Scope

Phase 16 replaces the proposed screen-mirroring direction with a diagnostics-first
Android device workspace. The first increment is a read-only health snapshot over
an already-authorised USB ADB or Wi-Fi ADB endpoint.

It does **not** use scrcpy, capture screen video/audio, pair devices, connect
endpoints, install applications, change settings, or execute arbitrary shell
commands.

## Implemented in this increment

- The technician selects a currently authorised ADB endpoint in Connectivity.
- The API independently refreshes `adb devices -l` and refuses missing,
  offline or unauthorised targets before running diagnostic queries.
- A typed allowlist collects:
  - Android manufacturer, model, device/product, release, SDK, build ID and
    security patch level through individual `getprop` property queries.
  - Android-reported battery level, charging state, health, voltage and
    temperature through `dumpsys battery`.
  - The `/data` filesystem capacity and use through `df -k /data`.
- All subprocess calls use argument arrays, bounded timeouts and no shell.
- The report masks the selected endpoint, records a read-only audit event and
  states the limitations of the measurements.
- Only the three named diagnostic sections are accepted; the API does not
  accept arbitrary commands or command arguments.

## Run locally

From the repository root in PowerShell:

```powershell
python -m pip install -e ".[test]"
alembic upgrade head
ruff check .
python -m compileall -q app alembic tests tools
python -m pytest -q
.\scripts\launch_api.ps1
```

Open `http://127.0.0.1:8765/ui`, sign in, and select **Connectivity**.
Refresh devices, select an authorised USB ADB or Wi-Fi ADB row, then choose
**Run device health checks**. The service refreshes ADB authorisation before
collecting evidence.

For the known Samsung Galaxy M13 test handset, verify that the returned model
and Android build values match the phone's Settings → About phone / Software
information. The test must be performed with the handset connected to the
same computer that runs the Penrose API.

## Safety and interpretation

- ADB state must be `device`; `unauthorized`, `offline`, missing or stale
  endpoints are rejected.
- The service does not attempt to repair ADB authorisation or network reachability.
- Battery health is Android's software-reported status. It is not a measured
  battery capacity, cycle count or electrical load test.
- Storage evidence covers `/data`, not every partition or removable SD card.
- This increment does not test sensors, cameras, microphones, speakers,
  displays, buttons, charging current, USB cable quality or radio hardware.
  Those require separately designed, supported test procedures and must never
  be marked passed without actual evidence.
- No raw ADB serial or network endpoint is written into the new audit event.
- Device changes remain outside this phase. Later interactive operations must
  each have a typed operation, permission check, explicit confirmation,
  precondition checks, bounded execution and an audit record.
