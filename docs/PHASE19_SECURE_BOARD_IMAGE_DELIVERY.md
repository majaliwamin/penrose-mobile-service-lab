# Phase 19 — secure board image delivery

- Serves only locally curated assets attached to one exact board catalogue record.
- Requires an explicit front/back layer, independently verified asset record, verified HTTPS source, and source-level display rights.
- Re-checks SHA-256 on every request; rejects missing files, path traversal, symlinks, unsupported formats, invalid signatures and assets over 12 MiB.
- Only PNG, JPEG and WebP are accepted. SVG and arbitrary remote URLs are not served.
- The API uses existing `diagnostics.view` authorization and never accepts a client-supplied filesystem path.
- The workspace renders returned data URIs and displays source provenance. Empty or uncurated catalogues remain in the unavailable state.
- No image is included for the Samsung Galaxy M13 SM-M135FU: no independently verified, rights-cleared exact physical PCB revision reference is currently curated.
- No device commands, probing, repair actions or hardware mutation are performed.


## Live-device identity gate

The image endpoint requires a freshly connected device with live-detected manufacturer, model and variant, plus one unambiguous physical PCB revision independently approved by a different administrator for that same opaque device reference. Android boot revision hints and browser-selected catalogue values are not accepted as physical PCB evidence. The endpoint then resolves the exact revision through the curated `board_references/registry.json`, verifies provenance, rights, image checksum and component-map evidence, and returns only that exact local image. The registry currently has no entries, so no image is currently served for the Galaxy M13 SM-M135FU; this remains an intentional fail-closed result.


## Validation note
The automated suite supplies a synthetic, explicitly detected identity only to exercise the local asset verifier. Production HTTP delivery remains gated until live server-side device detection can provide equivalent evidence.
