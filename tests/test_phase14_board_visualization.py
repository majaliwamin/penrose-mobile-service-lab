"""Phase 14 fail-closed motherboard visual localisation tests."""
import hashlib

from app.services.diagnostics.board_visualization import resolve_board_visualization


def _identity():
    return {
        "manufacturer": {"value": "Samsung", "status": "detected"},
        "model": {"value": "SM-M135FU", "status": "detected"},
        "variant": {"value": "Galaxy M13", "status": "detected"},
        "hardware_revision": {"value": "REV1", "status": "verified"},
    }


def _reference(digest):
    return {
        "manufacturer": "Samsung", "model": "SM-M135FU", "variant": "Galaxy M13",
        "board_revision": "REV1", "asset_path": "board-reference.bin",
        "asset_sha256": digest, "side": "front",
        "source_url": "https://service.example.test/board-reference",
        "source_title": "Verified service board reference", "rights_basis": "licensed",
        "verified_by": "curator@example.test", "source_verified": True,
        "board_map_verified": True,
        "components": [{
            "name": "charging connector area", "circuit": "USB charging",
            "x": 0.42, "y": 0.63, "radius": 0.04, "side": "front",
            "fault_codes": ["usb_charging_path_suspected"],
            "map_evidence_ref": "map-evidence:abc123",
        }],
    }


def test_missing_reference_fails_closed_for_detected_galaxy_m13():
    result = resolve_board_visualization(_identity(), ["usb_charging_path_suspected"])
    assert result["status"] == "unavailable"
    assert result["image"] is None and result["markers"] == []
    assert result["safety"]["generated_image"] is False


def test_exact_verified_reference_returns_only_evidence_linked_marker(tmp_path):
    asset = tmp_path / "board-reference.bin"
    asset.write_bytes(b"curated real board image bytes")
    digest = hashlib.sha256(asset.read_bytes()).hexdigest()
    result = resolve_board_visualization(
        _identity(), ["usb_charging_path_suspected", "unmapped_fault"],
        registry=[_reference(digest)], asset_root=tmp_path)
    assert result["status"] == "available"
    assert len(result["markers"]) == 1
    assert result["markers"][0]["component"] == "charging connector area"
    assert result["markers"][0]["interpretation"] == "suspected_area_for_technician_inspection"
    assert result["safety"]["guessed_coordinates"] is False


def test_wrong_model_variant_or_board_revision_never_falls_back(tmp_path):
    asset = tmp_path / "board-reference.bin"
    asset.write_bytes(b"real")
    reference = dict(_reference(hashlib.sha256(b"real").hexdigest()), model="SM-M135F")
    result = resolve_board_visualization(_identity(), registry=[reference], asset_root=tmp_path)
    assert result["status"] == "unavailable" and result["markers"] == []


def test_inferred_or_missing_identity_is_not_accepted():
    identity = _identity()
    identity["hardware_revision"]["status"] = "inferred"
    result = resolve_board_visualization(identity)
    assert result["status"] == "unavailable"
    assert "independently approved physical pcb evidence" in result["reason"].casefold()


def test_checksum_mismatch_suppresses_image_and_markers(tmp_path):
    asset = tmp_path / "board-reference.bin"
    asset.write_bytes(b"changed image")
    reference = _reference(hashlib.sha256(b"original image").hexdigest())
    result = resolve_board_visualization(_identity(), ["usb_charging_path_suspected"],
                                         registry=[reference], asset_root=tmp_path)
    assert result["status"] == "unavailable"
    assert result["image"] is None and result["markers"] == []


def test_unverified_rights_or_component_map_suppresses_visual(tmp_path):
    asset = tmp_path / "board-reference.bin"
    asset.write_bytes(b"real")
    digest = hashlib.sha256(b"real").hexdigest()
    for changes in ({"rights_basis": "unknown"}, {"board_map_verified": False}):
        reference = dict(_reference(digest), **changes)
        result = resolve_board_visualization(_identity(), ["usb_charging_path_suspected"],
                                             registry=[reference], asset_root=tmp_path)
        assert result["status"] == "unavailable" and result["markers"] == []


def test_unmapped_fault_does_not_create_a_marker(tmp_path):
    asset = tmp_path / "board-reference.bin"
    asset.write_bytes(b"real")
    result = resolve_board_visualization(_identity(), ["generic_power_issue"],
        registry=[_reference(hashlib.sha256(b"real").hexdigest())], asset_root=tmp_path)
    assert result["status"] == "available"
    assert result["markers"] == []
    assert result["safety"]["hardware_fault_confirmed"] is False



def test_device_reported_revision_hint_is_not_accepted_as_physical_pcb_revision():
    identity = _identity()
    identity["hardware_revision"]["status"] = "detected"
    result = resolve_board_visualization(identity)
    assert result["status"] == "unavailable"
    assert "independently approved physical pcb evidence" in result["reason"].casefold()
