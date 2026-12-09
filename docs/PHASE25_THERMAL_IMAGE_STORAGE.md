# Phase 25 — Persistent thermal evidence and case viewer

- Stores original thermal image bytes and JSON provenance sidecars under the PENROSE_DATA_DIR/thermal-evidence directory (or platform app-data directory).
- Requires a technician case reference so multiple captures can be grouped and compared.
- Uses atomic temporary-file replacement and SHA-256 re-verification when an image is read.
- Adds authenticated list and image-read endpoints; list responses omit image bytes.
- Dead Phone Laboratory adds image upload, capture listing, and a two-image side-by-side comparison.
- The case reference is a technician-entered grouping label, not a foreign key to the repair database.
- Storage is local to the server instance. On ephemeral hosting, files can be lost on restart/redeploy unless a persistent disk/volume is configured and mounted at PENROSE_DATA_DIR.
- No radiometric decoding, automatic hotspot detection, PCB component localisation, or temperature inference is added.
