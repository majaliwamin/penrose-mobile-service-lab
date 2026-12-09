# Phase 19 — secure board image delivery

- Serves only locally curated assets attached to one exact board catalogue record.
- Requires an explicit front/back layer, independently verified asset record, verified HTTPS source, and source-level display rights.
- Re-checks SHA-256 on every request; rejects missing files, path traversal, symlinks, unsupported formats, invalid signatures and assets over 12 MiB.
- Only PNG, JPEG and WebP are accepted. SVG and arbitrary remote URLs are not served.
- The API uses existing `diagnostics.view` authorization and never accepts a client-supplied filesystem path.
- The workspace renders returned data URIs and displays source provenance. Empty or uncurated catalogues remain in the unavailable state.
- No image is included for the Samsung Galaxy M13 SM-M135FU: no independently verified, rights-cleared exact physical PCB revision reference is currently curated.
- No device commands, probing, repair actions or hardware mutation are performed.
