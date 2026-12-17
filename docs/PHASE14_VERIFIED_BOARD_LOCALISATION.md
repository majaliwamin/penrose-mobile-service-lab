# Phase 14 — Verified Motherboard Visual Localisation

## Purpose

Resolve a motherboard reference only from the phone identity already detected
by the diagnostics system. A matching image may be displayed with component
markers only when its exact board revision, provenance, display rights, local
asset checksum and component map have all been curator-verified.

## Fail-closed matching

The resolver requires live-detected (not inferred) manufacturer, model and
variant, plus a physical PCB revision with status `verified` from the separate
independent administrator approval workflow. It requires one unique registry
entry matching all four values exactly. It does not use family-name, chipset, approximate model, or
nearest-revision fallback.

A registry entry must include an HTTPS source URL, source title, rights basis
(owned, licensed, redistribution_permitted, or public_domain), verifier,
source verification, board-map verification, local asset path and SHA-256
checksum. Component markers additionally require a mapped diagnostic finding
code, normalized coordinates, component name and map evidence reference.

## Current coverage

No board image or component map is bundled by this phase. Consequently, a
Galaxy M13 (SM-M135FU) or any other handset currently receives an explicit
"unavailable" result until an exact board revision reference is independently
verified and added through the curated registry. This is intentional; generic
repair photos, unlicensed boardviews, AI-generated imagery and guessed
component positions are not acceptable substitutes.

## Safety

- No user-uploaded images and no generated images.
- No device commands, scans, pairing, connection changes or hardware writes.
- Markers describe a suspected inspection area, never a confirmed hardware fault.
- Missing identity, missing revision, ambiguous matches, bad provenance,
  unavailable assets, checksum mismatches and unverified maps all suppress the
  image and markers.
