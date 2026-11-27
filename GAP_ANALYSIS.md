# Phase 6 gap analysis and implementation

The supplied Phase 6 artifact passed its five visible tests, but several
real-world and integration gaps remained. This document records what was found
and what was implemented.

## Gaps found

1. **`getprop` parser did not match actual ADB output.** `adb shell getprop`
   prints `[ro.product.model]: [CK8]`; the original parser only accepted
   `ro.product.model: [CK8]`. On a real phone every property lookup would have
   returned empty values.
2. **`adb devices -l` parser accepted non-device lines.** The common
   `daemon started successfully *` line was interpreted as a device named
   `daemon` in state `started`. Unknown state tokens were also treated as
   devices.
3. **Chipset heuristic used an overly broad `mt` substring.** Values such as
   `som.custom` could be misclassified as MediaTek; SoC-family codes used
   loose prefixes without word boundaries.
4. **Serial validation was too permissive.** Whitespace was rejected, but
   shell metacharacters such as `;` and `$(...)` were accepted. Argument arrays
   prevent shell execution, but invalid serials should still be rejected early.
5. **Log-limit handling could raise.** A non-numeric `log_lines` value raised
   `ValueError` instead of falling back to the documented default.
6. **Battery codes were opaque.** Raw `status`/`health` numbers were returned
   without human-readable labels; missing battery data was not distinguished
   in the snapshot model.
7. **No CLI or JSON export path.** The documented usage was library-only;
   service-lab users had no way to list devices, run diagnostics, or save a
   report without writing Python.
8. **No project metadata / pytest configuration.** Importing `app...` depended
   on the caller's working directory and there was no installable entry point.
9. **Duplicate `import pytest`** in the supplied test file.

## Implemented changes

- Rewrote `parse_properties` to accept `[key]: [value]`, `key: [value]`, and
  unbracketed values, while preserving colons/brackets inside values and empty
  values.
- Hardened `parse_battery` for indented keys and bracket-wrapped forms.
- Replaced chipset matching with word-boundary regular expressions for
  MediaTek, Qualcomm, Exynos, and Google Tensor tokens.
- Added strict serial validation and exported `is_valid_serial`.
- Added `normalise_log_limit` with a default of 150 and a hard cap of 300.
- Reworked ADB/Fastboot device enumeration to ignore headers, blank lines,
  daemon notices, and non-device state tokens; added findings for
  `recovery`, `sideload`, and `no permissions` states.
- Added `battery_status_label` and `battery_health_label` to
  `AndroidDeviceSnapshot` while retaining the original raw fields.
- Added `cli.py` / `__main__.py` with `--list`, `--all`, `--serial`, `--logs`,
  `--json`, and `--output`, plus an installed `android-diagnostics` script.
- Added `pyproject.toml` with `pythonpath = ["."]` for pytest and package
  metadata.
- Expanded the test suite from 5 to 25 tests covering real ADB formats, device
  enumeration edge cases, log bounding, serial validation, CLI JSON output,
  and battery labels.
- Updated README and engine documentation; removed the duplicate import.

All diagnostics remain read-only, subprocesses still use `shell=False`, and log
collection remains opt-in and bounded to 300 lines.
