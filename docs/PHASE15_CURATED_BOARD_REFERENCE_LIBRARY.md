# Phase 15 — Curated Motherboard Reference Library

## Purpose

Provide one controlled registry for genuine motherboard reference images and
revision-specific component maps. The registry is metadata, not a source of
unverified images. It is intentionally initialized with zero entries.

## Required curation for every reference

A reference can be admitted only when a curator records:

- Exact detected manufacturer, model, variant and physical board revision.
- A genuine local image asset and its SHA-256 checksum.
- Image side/orientation and an HTTPS source URL/title.
- An explicit display-rights basis: owned, licensed,
  redistribution_permitted, or public_domain.
- Named verifier and separate source/map verification flags.
- Component names, normalized image coordinates, supported diagnostic
  finding codes and an evidence reference for every component map.

Duplicate exact model/variant/revision entries are rejected. The registry
loader rejects malformed metadata, non-HTTPS sources, unsupported rights,
unverified sources/maps, invalid checksums, and out-of-range marker geometry.

## Adding a reference

1. Obtain the genuine board image from manufacturer/service documentation or
   a reputable boardview provider.
2. Confirm the exact board revision; a retail model code alone is insufficient.
3. Confirm that internal storage and in-app display are permitted by the
   source's licence or written permission. A source URL alone is not permission.
4. Verify image orientation and map each component from the matching boardview.
5. Record evidence for the image and component map, calculate SHA-256, and
   place the image under
   `app/resources/board_references/<manufacturer>/<model>/<revision>/`.
6. Add the metadata to `registry.json` and run the registry and resolver tests.
7. Review provenance and rights before merging.

Where a provider permits viewing but not redistribution, do not copy its image
into the app. A separately reviewed link-only workflow may be added later.

## Current coverage

The registry is empty. No image is currently approved for the Galaxy M13
(SM-M135FU) or any other handset. Exact hardware revision must also be detected;
if the phone exposes only a model code, visual localisation remains unavailable.

## Safety and privacy

- No generated or user-uploaded motherboard imagery.
- No approximate model or revision fallback and no guessed coordinates.
- Component highlights are suspected inspection areas, not confirmed faults.
- Do not store device serial numbers, IMEI, USB identifiers or personal data in
  the board reference registry.
- Registry validation does not itself prove authenticity or grant rights; a
  human curator must verify the cited evidence and rights.
