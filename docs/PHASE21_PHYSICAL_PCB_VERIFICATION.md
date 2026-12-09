# Phase 21: physical PCB revision evidence and independent approval

## Purpose
Provide an auditable workflow for recording the physical PCB marking of a currently connected phone and obtaining independent human approval. Software-reported boot revision hints are not accepted as physical PCB revision evidence.

## Technician submission
- The API offers targets only for fresh connected observations with explicitly detected manufacturer, model and variant.
- Raw device identifiers are never returned to the browser; a SHA-256-derived opaque device reference binds the submission to the current observation.
- The technician records the physical PCB revision and printed marking, an HTTPS provenance reference, its title, and a photograph.
- Only JPEG, PNG and WebP evidence up to 512 KiB are accepted. The server validates file signatures, stores the image in the application SQLite database and computes SHA-256 itself.
- The submitting actor is taken from the authenticated session, not from a caller-supplied technician field.

## Independent review
- Evidence starts in pending state.
- Only an administrator can approve or reject it.
- The reviewer must be different from the submitting technician.
- Approval requires explicit confirmation, an HTTPS authoritative verification reference and explanatory notes.
- The service stores reviewer identity, decision and timestamps with the evidence record.

## Safety and limitations
- A photograph or approval record does not itself establish a live operating-system hardware revision. It documents a physical inspection linked to a fresh detected device observation.
- Approval does not bypass the existing board catalogue, exact model/variant/revision match, independent board-map verification, image rights, asset checksum or Phase 19 image-delivery gates.
- No generic or generated motherboard images are used. No component location is guessed.
- This workflow does not trigger discovery, execute device commands, pair, connect, modify, reboot, flash or repair a phone.
- Physical inspection is performed by a qualified technician; users are not instructed to disassemble their phones.

## API
- GET /api/hardware/verification/targets
- GET /api/hardware/verification
- GET /api/hardware/verification/{id}/image
- POST /api/hardware/verification
- POST /api/hardware/verification/{id}/approve
- POST /api/hardware/verification/{id}/reject

All routes use existing diagnostics.view authentication; approval and rejection additionally require the administrator role.


## Integration with live device identity and board visualization

- The opaque device reference from a fresh connectivity observation binds approved PCB evidence to that same endpoint and exact detected manufacturer/model/variant.
- The server exposes a physical PCB revision to board matching only when approved records agree on one revision and one printed marking. Conflicting approved evidence remains unavailable.
- The board-image API requires a fresh matching device and an approved physical revision, then resolves only an exact entry in the curated board reference registry.
- A physical PCB revision is represented as independently verified evidence, not as an Android/Fastboot-detected property.
- Component markers are returned only when the curated registry has evidence-backed coordinates matching diagnostic finding codes. The current hardware route does not yet associate a live diagnostic session with the selected device; therefore it does not claim to localize a live fault.
