# Penrose Intelligence — Phase 3 Knowledge Intelligence

## Scope
Phase 3 adds deterministic, provenance-aware retrieval over explicitly approved
knowledge. The first implementation provides a bounded lexical retriever and a
small built-in set of general Android host/device troubleshooting references.
It is designed to be extended with approved OEM manuals, firmware metadata and
verified repair cases.

## Safety and quality controls
- Sources must be explicitly marked approved before indexing.
- Supported source classes: manuals, troubleshooting, error codes, verified
  cases and firmware metadata.
- Every result includes source ID, title, type, approval state, optional model
  scope/version/reference, and a relevance score.
- Manufacturer/model-scoped sources are not returned for a conflicting device.
- Query, document, excerpt and result counts are bounded.
- Unapproved drafts are excluded; there is no unrestricted web scraping.
- Retrieved text is untrusted evidence, not instructions. It cannot override
  assistant safety rules or trigger commands.
- Built-in entries cover ADB unauthorized/offline, Fastboot not detected and
  MTP-only visibility. They are generic diagnostic explanations, not OEM repair
  specifications.

## Current limitations
This phase provides the retrieval core and test coverage. It does not yet
provide a UI document-import workflow, persistent manual library, PDF/OCR
pipeline, semantic embeddings, or a production verified-case approval queue.
Those require separate storage, permissions, source review and UI integration.
No manual or repair case is represented as OEM-verified unless its metadata
explicitly says so. Device actions remain outside the knowledge layer.
