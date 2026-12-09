# Phase 17 — Hardware Intelligence Catalogue

## Purpose

Create a structured, source-aware knowledge layer for the Penrose Hardware
Intelligence subsystem. It is the common data contract for future schematic
and boardview viewers, component lookup, net tracing, test-point guidance,
repair-case retrieval and measurement interpretation.

## Included

- A versioned JSON catalogue with an initially empty data set.
- Strict validation of source provenance, publisher, HTTPS URL, explicit
  display rights and independent rights/source verification.
- Exact board identity: manufacturer, model, variant and physical board revision.
- Component records with evidence-linked maps; normalized coordinates are
  accepted only when the map is explicitly verified.
- Net connectivity constrained to components on the same exact board.
- Test points linked to a component or net and documented measurement kinds.
- Repair cases with documented symptoms, observations, outcomes and separate
  outcome evidence for cases labelled verified.
- Measurements tied to a known test point, method/condition, unit and evidence.

## Safety and data policy

- The registry starts empty. No third-party schematic, boardview, image,
  datasheet or repair case is copied into the repository.
- A source is displayable only when its source and rights have been independently
  verified and its explicit rights basis permits the intended display.
- No coordinates are inferred from photos, model-family similarity or AI output.
- A component marker represents a mapped inspection location, not a confirmed fault.
- Measurements are reference evidence, not universal pass/fail thresholds;
  operating conditions and source evidence must be shown by future UI.
- This phase adds no device commands, scans, pairing, shell access, electrical
  instrument activation, repair automation or hardware mutation.

## Catalogue collections

| Collection | Role |
|---|---|
| sources | Provenance, licence/rights and reference metadata |
| boards | Exact device/PCB identity |
| components | Component identity, function and optional verified map |
| nets | Evidence-backed connectivity between components |
| test_points | Physical measurement locations and supported methods |
| repair_cases | Documented symptom/observation/outcome records |
| measurements | Condition-specific reference measurements |

## Next phases

1. Build a local interactive schematic/boardview renderer that consumes only
   validated, locally available, rights-cleared assets.
2. Add component search and cross-reference lookup (datasheets, pinouts and
   functional descriptions).
3. Add net tracing and test-point navigation using validated connectivity.
4. Add measurement comparison with condition-aware references; never treat
   undocumented nominal values as diagnostic truth.
5. Retrieve verified repair cases into the technician report and Penrose
   Intelligence Assistant with source citations and confidence boundaries.
6. Add evidence-backed fault-area overlays using the exact-revision resolver
   from Phase 14 and curated references from Phase 15.

## Validation

Run the repository CI workflow. The Phase 17 tests cover empty catalogue
handling, rights checks, exact board identity, cross-board net rejection,
verified map coordinates, test-point references, repair outcome evidence,
measurement provenance and duplicate IDs.
