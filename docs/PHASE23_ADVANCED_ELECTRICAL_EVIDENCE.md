# Phase 23 — Advanced electrical evidence capture

## Scope

This increment expands the dead-phone bench workflow so technicians can record board-level evidence without pretending Penrose is already connected to a multimeter, oscilloscope, thermal camera or programmable power supply.

Supported additional observations:

- Diode-mode drop voltage (V)
- Named board rail voltage (V)
- Named rail resistance to ground (ohm)
- Thermal temperature (C)
- Boot/current-profile sample (A)
- Power-button line voltage (V)
- USB-C CC line voltage (V)

Each measurement retains its metric-specific unit, source, evidence reference and optional timestamp. Board-level diode, rail and thermal observations require a named test point or rail reference. Optional instrument model/asset identity and test conditions improve reproducibility.

## Interpretation policy

- The API validates units, finite non-negative numeric values and required test-point metadata.
- The system reports measurement metadata completeness.
- No generic voltage, resistance, diode-drop, current or temperature threshold is used to declare a component faulty.
- No PMIC, charging IC, CPU, memory, storage or motherboard fault is confirmed by these observations alone.
- Interpretation still requires exact model identity, independently verified physical PCB revision and authoritative matching service/boardview references.
- A recorded instrument observation is not equivalent to a live Penrose instrument connection. No instrument protocol or physical hardware validation is claimed.

## Verification

New tests cover required test-point metadata, provenance capture, thermal/current observations and the invariant that conclusions remain unconfirmed without corroborating evidence.
