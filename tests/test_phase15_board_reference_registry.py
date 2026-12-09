"""Phase 15 curated motherboard reference registry tests."""
import hashlib
import json

import pytest

from app.services.diagnostics.board_reference_registry import (
    load_board_reference_registry,
    validate_board_reference_registry,
)


def _entry():
    return {
        "manufacturer": "Samsung",
        "model": "SM-M135FU",
        "variant": "Galaxy M13",
        "board_revision": "REV1",
        "asset_path": "Samsung/SM-M135FU/REV1/front.png",
        "asset_sha256": hashlib.sha256(b"verified image").hexdigest(),
        "side": "front",
        "source_url": "https://service.example.test/reference",
        "source_title": "Licensed service reference",
        "rights_basis": "licensed",
        "verified_by": "approved-curator",
        "source_verified": True,
        "board_map_verified": True,
        "components": [{
            "name": "USB charging connector",
            "circuit": "USB charging",
            "x": 0.42,
            "y": 0.63,
            "radius": 0.04,
            "side": "front",
            "fault_codes": ["usb_charging_path_suspected"],
            "map_evidence_ref": "evidence:board-map-001",
        }],
    }


def test_empty_registry_is_valid_and_has_no_unverified_images():
    assert validate_board_reference_registry({"schema_version": 1, "references": []}) == []


def test_repository_registry_loads_empty(tmp_path):
    path = tmp_path / "registry.json"
    path.write_text(json.dumps({"schema_version": 1, "references": []}), encoding="utf-8")
    assert load_board_reference_registry(path) == []


def test_complete_curated_entry_is_accepted():
    result = validate_board_reference_registry({"schema_version": 1, "references": [_entry()]})
    assert len(result) == 1
    assert result[0]["model"] == "SM-M135FU"


@pytest.mark.parametrize("change", [
    {"source_url": "http://not-secure.example/reference"},
    {"rights_basis": "unknown"},
    {"source_verified": False},
    {"board_map_verified": False},
    {"asset_sha256": "not-a-hash"},
    {"verified_by": ""},
])
def test_unverified_provenance_or_rights_are_rejected(change):
    entry = dict(_entry(), **change)
    with pytest.raises(ValueError):
        validate_board_reference_registry({"schema_version": 1, "references": [entry]})


def test_duplicate_exact_board_identity_is_rejected():
    entry = _entry()
    with pytest.raises(ValueError, match="duplicates"):
        validate_board_reference_registry({"schema_version": 1, "references": [entry, entry]})


def test_component_coordinates_must_be_verified_and_normalized():
    entry = _entry()
    entry["components"][0]["x"] = 1.5
    with pytest.raises(ValueError, match="normalized bounds"):
        validate_board_reference_registry({"schema_version": 1, "references": [entry]})


def test_missing_component_evidence_is_rejected():
    entry = _entry()
    entry["components"][0]["map_evidence_ref"] = ""
    with pytest.raises(ValueError, match="map_evidence_ref"):
        validate_board_reference_registry({"schema_version": 1, "references": [entry]})
