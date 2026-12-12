# Software bill of materials and licensing notes

The application is written in Python and uses only a small number of runtime
libraries. No firmware binaries, OEM signing keys or third-party executables are
bundled with this repository.

## Direct Python dependencies

| Package | Use | Licence (from package metadata; verify upstream) |
| --- | --- | --- |
| SQLAlchemy | Firmware repository persistence | MIT |
| Alembic | Schema migrations | MIT |
| psycopg | Optional PostgreSQL driver (`[postgres]` extra) | LGPL-3.0-only (verify upstream) |
| PySide6 | Optional desktop workspace (`[ui]` extra) | LGPLv3/GPLv3/commercial; see Qt/PySide6 distribution |
| pyserial | Optional serial instrument discovery (`[instruments]` extra) | BSD-3-Clause |
| pyusb | Optional USB instrument discovery (`[instruments]` extra) | BSD-3-Clause |
| hidapi | Optional HID instrument discovery (`[instruments]` extra) | BSD-3-Clause/GPLv3; verify upstream |
| pyvisa | Optional bench instrument discovery (`[instruments]` extra) | BSD-3-Clause |
| pytest | Optional test runner (`[test]` extra) | MIT |
| ruff | Development linting only | MIT |
| construct | Optional `[tools]`, reserved for future binary parsers | MIT |
| protobuf | Optional `[tools]`, reserved for future payload parsing | BSD-3-Clause |
| lz4 | Optional `[tools]`, reserved for compressed payload support | BSD-2-Clause |
| zstandard | Optional `[tools]`, reserved for compressed payload support | BSD-3-Clause |

At validation time, SQLAlchemy and Alembic were installed. psycopg, PySide6,
pyserial, pyusb, hidapi, pyvisa, construct, protobuf, lz4 and zstandard were
**not** installed. UI code and instrument drivers are therefore syntax/import
checked only where available and were not launched in that environment. The
Phase 8 and Phase 9 PDF writers use only the Python standard library; PDF
parsing libraries are not required at runtime.

## Standard library components used

`argparse`, `dataclasses`, `datetime`, `enum`, `gzip`, `hashlib`, `importlib.metadata`,
`json`, `logging`, `os`, `pathlib`, `re`, `sqlite3` (tests), `struct`, `subprocess`,
`tarfile`, `zipfile` and PySide6 Qt modules when the UI extra is installed.

## Optional external utilities (not bundled)

| Utility | Purpose | Notes |
| --- | --- | --- |
| `adb` | Phase 6/8 read-only diagnostics and Phase 9 named repair operations | Android SDK Platform Tools; must be on `PATH` or configured with `ADB_PATH`. Modifying use requires `PENROSE_REPAIR_ALLOW_MODIFYING=1`. |
| `fastboot` | Read-only enumeration and Phase 9 named repair operations | Same SDK. Phase 8 uses only read-only commands; Phase 9 uses catalog operations with preflight and confirmation. |
| `payload-dumper-go` | Optional `payload.bin` partition enumeration | Not required for hashing/detection; see upstream licence and usage terms. |
| `unzip`, `tar`, `gzip` | Manual archive inspection outside the application | Provided by the operating system; not invoked by the firmware engine. |
| `openssl` | External verification experiments only | This release does not call it and does not claim signature verification. |

## Generating a snapshot

The generator records installed distributions and licence metadata from the
current interpreter:

```powershell
python tools/generate_sbom.py --format json --output docs/sbom.json
python tools/generate_sbom.py --format markdown
```

The generated inventory is an operational snapshot, not a legal audit. Package
metadata can be missing or abbreviated; always consult the upstream project for
authoritative licence text.
