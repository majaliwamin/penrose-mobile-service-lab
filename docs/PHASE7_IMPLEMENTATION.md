# Phase 7 — Firmware Intelligence and Workspace

## Scope and safety boundary

Phase 7 adds a local firmware repository and a read-only PySide6 workspace. It
does **not** implement or revisit FRP, screen-lock, bootloader or account bypass
analysis. It never flashes, unlocks, roots or modifies a device. Compatibility
results are advisory and are never treated as permission to install.

The Phase 6 diagnostic engine remains the source of connected-device facts.
Phase 7 only reads a Phase 6 report when the user asks for a comparison.

## Components

| Path | Responsibility |
| --- | --- |
| `app/core/config.py` | Data directory and extraction/decompression safety limits |
| `app/core/database.py` | SQLAlchemy engine/session factory and `init_db()` |
| `app/core/audit.py` | Append-only audit records for imports and comparisons |
| `app/models/firmware.py` | Firmware repository model, enums and assessment DTO |
| `app/models/audit.py` | Audit event model |
| `app/services/firmware/schemas.py` | Metadata, identification, integrity, import and device DTOs |
| `app/services/firmware/detector.py` | Format detection from names and magic bytes |
| `app/services/firmware/metadata.py` | Conservative metadata extraction with source recording |
| `app/services/firmware/integrity.py` | Hashing, archive validation and safe extraction |
| `app/services/firmware/repository.py` | Searchable SQLite repository and duplicate lookup |
| `app/services/firmware/compatibility.py` | Deterministic four-status compatibility rules |
| `app/services/firmware/importer.py` | Guided import workflow and audit trail |
| `app/services/firmware/workspace.py` | UI-facing facade |
| `app/api/server.py` | Local JSON API exposing the read-only workspace |
| `app/ui/firmware_workspace.py` | Overview, Repository, Inspector and Import tabs |
| `app/ui/main_window.py` | Combines Phase 6 diagnostics with the firmware workspace |
| `alembic/versions/001_phase7_firmware_repository.py` | Repository and audit schema migration |

## Repository fields

`firmware_packages` stores: manufacturer, exact model, codename, hardware
revision, chipset manufacturer/model, Android version, build number, build
fingerprint, security patch level, region, release date, package format,
filename, absolute file path, file size, SHA-256, import timestamp, source URL,
source classification, signature status, archive status, compatibility status
and explanation, notes, and JSON snapshots of metadata, integrity, archive
contents and detected partitions.

`audit_events` records imports, dry runs and compatibility checks with actor,
timestamp and JSON details.

The Alembic migration checks for existing tables before creating them, so
`alembic upgrade head` is safe on a database that was initialised by
`init_db()`. Existing records are preserved.

## Format detection

Detected formats: `ZIP`, `TAR`, `TAR.MD5`, `TGZ`, `GZ`, `IMG`, `SPARSE_IMG`,
`PAYLOAD.BIN`, `OTA`, `SAMSUNG`, `PARTITION_IMAGE` and `UNSUPPORTED`.

Detection uses file names, extensions and magic bytes. Archive listings are read
only when the container can be opened. Every identification records its reasons
and confidence so the UI can explain why a format was selected.

## Integrity and trust model

The integrity engine calculates SHA-256 and legacy MD5 and records these states
separately:

- **hash calculated** — bytes were read consistently; no authenticity claim;
- **hash matched reference** — only when the caller supplies a trusted SHA-256;
- **signature verified** — only when an OEM signature is actually validated;
- **signature unavailable** — the normal state for this release.

Archive validation covers ZIP CRC checks, TAR structure, embedded `.tar.md5`
checksums, gzip streams and Android sparse image headers/chunks. Unsafe member
paths, links/devices, excessive entry counts, oversized entries, suspicious
compression ratios and decompression bombs are rejected. `safe_extract()`
revalidates paths and limits before using the standard-library extractors with
`filter="data"` for TAR archives.

Corruption is distinguished from incompleteness where the container format
allows it (for example, a missing ZIP central directory or a truncated sparse
chunk). `payload.bin` is detected but its internal partitions are not parsed.

## Metadata rules

Filename-derived values are recorded as candidates unless corroborated by
embedded `build.prop` or `payload_properties.txt` values. Every field records
its source. Ambiguous patterns such as generic two-letter tokens are avoided;
manufacturer-only matches never establish identity.

## Compatibility rules

Only four results are returned:

- `COMPATIBLE`
- `POSSIBLY COMPATIBLE`
- `INCOMPATIBLE`
- `INSUFFICIENT INFORMATION`

Rules are deterministic and explained with reasons and evidence:

1. Invalid, incomplete or corrupt firmware is `INCOMPATIBLE`.
2. Manufacturer, model or codename conflicts are `INCOMPATIBLE`.
3. Missing device model, manufacturer, region, codename/hardware correspondence
   or firmware identity is `INSUFFICIENT INFORMATION`.
4. Region mismatch, Android downgrade/upgrade uncertainty, older security patch,
   chipset-family hint mismatch, unavailable signatures or unverified archives
   yield `POSSIBLY COMPATIBLE`.
5. `COMPATIBLE` requires positive identity agreement and no unresolved warnings.

No AI output, heuristic score or user preference can override these statuses.

## Guided import workflow

The importer reports each step: select file, detect format, calculate SHA-256,
extract metadata, list candidates, validate integrity, check duplicates, record
source classification, save metadata and generate a report. Source trust is
user-declared and is explicitly labelled as unverified. Dry runs (`save=False`)
produce a report and audit event without adding a repository row.

## Local JSON API

`python -m app.api.server` starts a loopback-only HTTP server on port 8765 by
default. Opening `http://127.0.0.1:8765/` in a browser shows a local web UI with
Overview, Repository, Firmware Inspector and Import Firmware tabs. `/ui` always
serves that UI; non-browser clients receive the JSON index at `/`. The API exposes:

- `GET /health` and `GET /` — service status and endpoint index;
- `GET /api/overview` — repository summary;
- `GET /api/firmware` — filtered search (`search`, `manufacturer`,
  `android_version`, `region`, `package_format`, `limit`);
- `GET /api/firmware/{id}` — full inspection result;
- `GET /api/audit` — recent audit events;
- `POST /api/import` — guided import from a JSON body containing `path`,
  optional `source_url`, `source_classification`, `expected_sha256`, `notes`
  and `save`;
- `POST /api/compare` — compare a package with `device` or `device_report`
  JSON from Phase 6.

Set `PENROSE_API_HOST` / `PENROSE_API_PORT` or use `--host` / `--port` to change
the bind address. The API is read-only with respect to devices; it only writes
to the local repository and audit log.

## Tests and validation

```powershell
python -m pytest -q
ruff check .
python -m compileall -q app
alembic upgrade head
```

Tests cover format detection, hashing, duplicates, archive validation, safe
extraction, corruption/incompleteness, metadata extraction, all compatibility
statuses, database persistence, migration idempotence and record preservation,
the import workflow, unsupported formats and malformed metadata. PySide6 import
is tested only when PySide6 is installed.

## Known limitations

- PySide6 is an optional dependency; UI runtime launch was not performed in the
  validation environment because PySide6 was not installed there. UI modules
  pass syntax compilation and are imported by tests when the package is present.
- `payload.bin` is detected and hashed, but partition enumeration requires an
  optional external utility such as `payload-dumper-go`.
- OEM cryptographic signature verification is a defined status but no OEM
  signing keys or signed metadata are bundled; verification remains unavailable.
- Region inference is intentionally conservative. Build fingerprints do not
  reliably encode a sales region, so unknown regions reduce the status rather
  than being guessed.
- The importer records file paths but does not copy or move firmware into a
  managed store. Files must remain available for re-inspection.
- No firmware is downloaded. Source URLs are recorded as user-supplied metadata
  only.
