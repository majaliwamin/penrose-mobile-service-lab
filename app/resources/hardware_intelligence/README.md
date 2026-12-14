# Hardware Intelligence reference catalogue

The catalogue is intentionally empty until Penrose has verified, rights-cleared, model-specific material. Do not add generated motherboard illustrations, guessed board revisions, scraped images without display rights, or guessed component coordinates.

## Adding a board reference

1. Identify the exact manufacturer, model, market variant and physical PCB revision. A model name or Android build property alone is not physical PCB revision evidence.
2. Obtain a service manual, boardview or other authoritative source. Record the HTTPS URL, publisher, title, reference type, rights basis, reviewer and independent rights/display permission checks in catalogue.json.
3. Add the approved image under assets/. Only PNG, JPEG and WebP are served. Record its SHA-256 digest with sha256sum, the exact asset_side (front or back), and the source image's pixel dimensions as asset_width and asset_height. The viewer uses these dimensions to align component markers without stretching the board image.
4. Set identity_verified: true only after an independent review of the exact model, variant and physical revision. source_id must reference a verified source with explicit display permission.
5. Add component records only when the source documents each component and its map evidence. Coordinates must be normalized (0–1) and require map_verified: true. Nets, test points, repair cases and measurements must reference existing records from the same exact board.

## Board image access gates

The API checks all of the following before returning an image:

- catalogue source and rights validation;
- safe relative asset path, supported image type and matching SHA-256;
- explicit front/back side match;
- selected physical PCB evidence record is independently approved;
- exact manufacturer, model, variant and PCB revision match;
- evidence record belongs to the device in the currently active workstation session; QR-linked evidence must belong to that exact QR session.

QR handset Build properties are identity hints, not physical board proof. QR physical evidence therefore remains pending until an administrator independently checks the photograph, variant and authoritative reference. The submitter cannot approve their own evidence.

## Current catalogue state

catalogue.json currently contains no board or source records. The UI must show that no motherboard image is available rather than inventing one. Actual model-specific board references still need to be supplied and independently reviewed.