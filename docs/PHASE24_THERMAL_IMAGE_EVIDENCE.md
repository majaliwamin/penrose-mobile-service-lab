# Phase 24 — Thermal image evidence pipeline

## Scope
Adds a bounded, provenance-aware intake endpoint for actual thermal-camera exports or screenshots. It validates base64, declared MIME type against file signature, image size, basic dimensions, instrument identity, capture context and technician annotations. The server computes a SHA-256 fingerprint.

## API
`POST /api/diagnostics/thermal-image-evidence` (requires the existing `diagnostics.run` permission) accepts:
- `image_base64`: base64 PNG/JPEG/WebP, maximum 700 KiB
- `mime_type` and `instrument` (required)
- optional `captured_at`, `capture_context` and up to 100 normalized-coordinate annotations

## Evidence rules
- Ordinary colour-mapped JPEG/PNG is visual-only. No palette-to-temperature conversion or automatic hotspot extraction is claimed.
- Optional annotation temperatures are explicitly labelled technician-supplied, not instrument-verified.
- Coordinates are normalized to the submitted image; they are not PCB component coordinates.
- No component localisation is emitted without an exact independently verified PCB revision and aligned board overlay.
- The endpoint fingerprints and validates the upload but does not persist image bytes. Durable case attachment storage and radiometric vendor-format decoding remain future work.
- A hotspot is a review target, not proof of a failed component. Compare with known-good boards and controlled capture conditions.

## Safety
No device access, power application, instrument activation, hardware writes or repair execution.
