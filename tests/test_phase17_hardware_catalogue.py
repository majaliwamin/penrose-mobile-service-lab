"""Tests for the Phase 17 hardware intelligence catalogue."""
import pytest

from app.services.diagnostics.hardware_catalogue import validate_hardware_catalogue


def _catalogue():
    return {
        "schema_version": 1,
        "sources": [{
            "id": "src-boardview-01",
            "title": "Licensed boardview reference",
            "publisher": "Example Service Library",
            "url": "https://service.example.test/boardview",
            "reference_type": "boardview",
            "rights_basis": "licensed",
            "verified": True,
            "rights_verified": True,
            "display_allowed": True,
            "verified_by": "curator-01",
        }],
        "boards": [{
            "id": "board-m135fu-rev1",
            "manufacturer": "Samsung",
            "model": "SM-M135FU",
            "variant": "Galaxy M13",
            "board_revision": "REV1",
            "source_id": "src-boardview-01",
            "identity_verified": True,
        }],
        "components": [
            {"id": "usb-conn", "board_id": "board-m135fu-rev1",
             "name": "USB connector", "source_id": "src-boardview-01",
             "map_evidence_ref": "evidence:map-01"},
            {"id": "charge-ic", "board_id": "board-m135fu-rev1",
             "name": "Charging IC", "source_id": "src-boardview-01",
             "map_evidence_ref": "evidence:map-02",
             "x": 0.45, "y": 0.62, "radius": 0.03, "map_verified": True},
        ],
        "nets": [{
            "id": "usb-vbus", "board_id": "board-m135fu-rev1",
            "name": "USB_VBUS", "source_id": "src-boardview-01",
            "component_ids": ["usb-conn", "charge-ic"],
        }],
        "test_points": [{
            "id": "tp-vbus", "board_id": "board-m135fu-rev1",
            "name": "VBUS test point", "source_id": "src-boardview-01",
            "evidence_ref": "evidence:tp-01", "net_id": "usb-vbus",
            "measurement_kinds": ["voltage", "continuity"],
        }],
        "repair_cases": [{
            "id": "case-no-charge-01", "board_id": "board-m135fu-rev1",
            "title": "No charging with verified VBUS interruption",
            "source_id": "src-boardview-01", "evidence_ref": "evidence:case-01",
            "symptoms": ["No wired charging"],
            "observations": ["VBUS continuity absent at documented test point"],
            "outcome": "Repair outcome documented in source",
            "verification_status": "verified",
            "outcome_evidence_ref": "evidence:outcome-01",
        }],
        "measurements": [{
            "id": "measurement-vbus-01", "test_point_id": "tp-vbus",
            "kind": "voltage", "condition": "battery connected; device off",
            "value": 5.0, "unit": "V", "source_id": "src-boardview-01",
            "evidence_ref": "evidence:measurement-01",
        }],
    }


def test_empty_catalogue_is_valid_and_returns_all_collections():
    result = validate_hardware_catalogue({"schema_version": 1})
    assert set(result) == {
        "sources", "boards", "components", "nets", "test_points",
        "repair_cases", "measurements",
    }
    assert all(value == [] for value in result.values())


def test_complete_evidence_linked_catalogue_is_accepted():
    result = validate_hardware_catalogue(_catalogue())
    assert result["boards"][0]["model"] == "SM-M135FU"
    assert result["nets"][0]["component_ids"] == ["usb-conn", "charge-ic"]


@pytest.mark.parametrize("change", [
    {"url": "http://insecure.example.test/ref"},
    {"rights_basis": "unknown"},
    {"verified": False},
    {"rights_verified": False},
    {"display_allowed": False},
])
def test_sources_without_verified_rights_are_rejected(change):
    payload = _catalogue()
    payload["sources"][0].update(change)
    with pytest.raises(ValueError):
        validate_hardware_catalogue(payload)


def test_board_requires_exact_revision_and_verified_identity():
    payload = _catalogue()
    payload["boards"][0]["board_revision"] = ""
    with pytest.raises(ValueError, match="board_revision"):
        validate_hardware_catalogue(payload)
    payload = _catalogue()
    payload["boards"][0]["identity_verified"] = False
    with pytest.raises(ValueError, match="identity_verified"):
        validate_hardware_catalogue(payload)


def test_component_coordinates_require_verified_map_and_normalized_values():
    payload = _catalogue()
    payload["components"][1]["map_verified"] = False
    with pytest.raises(ValueError, match="map_verified"):
        validate_hardware_catalogue(payload)
    payload = _catalogue()
    payload["components"][1]["x"] = 1.2
    with pytest.raises(ValueError, match="normalized bounds"):
        validate_hardware_catalogue(payload)


def test_net_cannot_connect_components_from_another_board():
    payload = _catalogue()
    payload["boards"].append({
        "id": "other-board", "manufacturer": "Other", "model": "X1",
        "variant": "X1", "board_revision": "REV-A",
        "source_id": "src-boardview-01", "identity_verified": True,
    })
    payload["components"].append({
        "id": "other-component", "board_id": "other-board",
        "name": "Other component", "source_id": "src-boardview-01",
        "map_evidence_ref": "evidence:other",
    })
    payload["nets"][0]["component_ids"].append("other-component")
    with pytest.raises(ValueError, match="same exact board"):
        validate_hardware_catalogue(payload)


def test_test_point_must_reference_component_or_net():
    payload = _catalogue()
    payload["test_points"][0].pop("net_id")
    payload["test_points"][0].pop("measurement_kinds")
    with pytest.raises(ValueError, match="component or net"):
        validate_hardware_catalogue(payload)


def test_verified_repair_case_requires_outcome_evidence():
    payload = _catalogue()
    payload["repair_cases"][0].pop("outcome_evidence_ref")
    with pytest.raises(ValueError, match="outcome_evidence_ref"):
        validate_hardware_catalogue(payload)


def test_measurements_must_be_tied_to_a_documented_test_point():
    payload = _catalogue()
    payload["measurements"][0]["test_point_id"] = "unknown-point"
    with pytest.raises(ValueError, match="unknown test point"):
        validate_hardware_catalogue(payload)


def test_duplicate_catalogue_ids_are_rejected():
    payload = _catalogue()
    payload["components"].append(dict(payload["components"][0]))
    with pytest.raises(ValueError, match="duplicates"):
        validate_hardware_catalogue(payload)
