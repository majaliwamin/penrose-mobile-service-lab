# Phase 6 — Android Diagnostic Engine

Read-only Android diagnostics using ADB/Fastboot. The engine uses only the Python
standard library. Install Android SDK Platform Tools and ensure `adb`/`fastboot`
are on `PATH`, or set `ADB_PATH` / `FASTBOOT_PATH`.

## Run the tests

```powershell
python -m pytest -q
```

## Library usage

```python
from app.engines.android_diagnostics import AndroidDiagnosticEngine

reports = AndroidDiagnosticEngine().diagnose_all()
for report in reports:
    print(report.to_dict())
```

Diagnose one device and include a bounded log excerpt:

```python
report = AndroidDiagnosticEngine().diagnose("TEST123", include_logs=True, log_lines=150)
```

## CLI usage

```powershell
python -m app.engines.android_diagnostics --list
python -m app.engines.android_diagnostics --all
python -m app.engines.android_diagnostics --serial TEST123 --logs 150 --output report.json
```

With the package installed, `android-diagnostics` is an equivalent command.
`--logs` is capped at 300 lines regardless of the requested value.

## Safety and privacy

Diagnostics are read-only; the engine never writes to a device and never invokes
a shell. Subprocesses use argument arrays with `shell=False`. Log collection is
opt-in and bounded. Logs can contain private information; review and redact
before sharing. ADB authorisation must be granted on-device.
