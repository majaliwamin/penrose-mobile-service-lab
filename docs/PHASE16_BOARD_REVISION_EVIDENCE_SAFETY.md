# Phase 16 — Physical Board Revision Evidence Safety

## Finding

Android may expose bootloader-provided properties such as
`ro.boot.revision`, `ro.boot.hardware.rev`, or vendor-specific equivalents.
Fastboot may expose `hwrev`. These values can be useful hints, but their names
and availability do not establish that they identify the physical PCB
silkscreen revision for a particular handset.

## Behaviour

- Software and Fastboot revision values are recorded as
  `boot_revision_hint` with inferred/low-confidence provenance.
- `hardware_revision` remains unavailable until a separately verified
  physical-board observation is supplied.
- A boot revision hint is never promoted to a PCB revision merely because it
  was returned by ADB or Fastboot.
- The Phase 14 visual resolver therefore continues to fail closed unless the
  exact physical board revision is independently verified.
- No new device commands are introduced. Existing ADB getprop and Fastboot
  getvar reads remain allowlisted and read-only.

## Verification route

For a technician-curated reference, verify the PCB revision from a legitimate
physical board marking or an authoritative manufacturer/service record that
explicitly ties the exact model variant to that PCB revision. Record the
inspection/evidence source and verifier. Do not infer it from Android build,
bootloader, CSC, chipset, USB VID/PID or model family.

## Galaxy M13 SM-M135FU status

Public M13 boardview leads found during research identify an M135F-family
board, but do not establish the exact SM-M135FU PCB revision. CPSchematicX
explicitly limits its content licence to personal viewing/repair use and
prohibits copying, downloading in bulk or republishing its diagrams. Its
content must not be bundled in Penrose without separate written permission.
SchemCAD presents a browser-based, paid boardview service for M135F/M135B
family devices; its listing does not establish the exact M135FU board revision
or grant Penrose rights to copy its image/assets. Link-only use, if approved,
must remain external to the curated local image library.

No board image is approved or bundled by this phase.
