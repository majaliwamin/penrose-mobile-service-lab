# Android Diagnostic Engine

## Commands used

- `adb devices -l`
- `adb -s SERIAL shell getprop`
- `adb -s SERIAL shell dumpsys battery`
- Optional `adb -s SERIAL logcat -d -t N`, capped at 300 lines.
- `fastboot devices` for devices not currently visible through ADB.

Subprocess execution uses argument arrays and `shell=False`; arbitrary user
shell commands are not run. Serials are validated before use (`[A-Za-z0-9._:-]`,
no whitespace or shell metacharacters).

## Parsing notes

`getprop` output is parsed in both real ADB form (`[ro.key]: [value]`) and the
simpler `ro.key: [value]` form used by older fixtures. Empty values are retained
as empty strings, and colons/brackets inside values are preserved. `dumpsys
battery` keys are whitespace-trimmed; raw numeric `status`/`health` values are
kept and human-readable labels are added separately.

`chipset_hint` is a heuristic based on word-boundary matches for known vendor
and SoC-family tokens. It is not board-level proof.

## Limitations

Manufacturer/model values can be missing or modified by custom ROMs. Battery
fields vary by OEM and do not measure true battery capacity. ADB authorisation
must be granted on-device; `unauthorized`, `offline`, `recovery`, `sideload`,
and `no permissions` states are reported as findings rather than probed.

Logcat may contain personal data, tokens and app details. Collection is opt-in
and bounded. Review/redact before export; never store passcodes or account
credentials.
