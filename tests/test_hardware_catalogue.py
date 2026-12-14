"""Security tests for the provenance-aware hardware catalogue."""
import pytest

from app.services.diagnostics.hardware_catalogue import validate_hardware_catalogue


def catalogue(board):
    return {
        "schema_version": 1,
        "sources": [{
            "id": "src-boardview",
            "title": "Manufacturer service reference",
            "publisher": "Example manufacturer",
            "verified_by": "independent-reviewer",
            "url": "https://example.com/service-reference",
            "rights_basis": "licensed",
            "verified": True,
            "rights_verified": True,
            "display_allowed": True,
            "reference_type": "boardview",
        }],
        "boards": [{
            "id": "board-example-rev-a",
            "manufacturer": "Example",
            "model": "Phone X",
            "variant": "Global",
            "board_revision": "REV-A",
            "source_id": "src-boardview",
            "identity_verified": True,
            **board,
        }],
        "components": [],
        "nets": [],
        "test_points": [],
        "repair_cases": [],
        "measurements": [],
    }


def test_empty_catalogue_is_valid():
    assert validate_hardware_catalogue({
        "schema_version": 1,
        "sources": [], "boards": [], "components": [], "nets": [],
        "test_points": [], "repair_cases": [], "measurements": [],
    })["boards"] == []


def test_board_image_path_requires_sha256():
    with pytest.raises(ValueError, match="asset_sha256 is required"):
        validate_hardware_catalogue(catalogue({"asset_path": "assets/board.png"}))


@pytest.mark.parametrize("asset_path", [
    "../outside.png",
    "/etc/passwd",
    "assets/../../outside.png",
])
def test_board_image_path_cannot_escape_catalogue_directory(asset_path):
    with pytest.raises(ValueError, match="relative path|stay inside"):
        validate_hardware_catalogue(catalogue({
            "asset_path": asset_path,
            "asset_sha256": "a" * 64,
            "asset_side": "front",
        }))


def test_board_image_path_requires_explicit_side():
    with pytest.raises(ValueError, match="asset_side must be front or back"):
        validate_hardware_catalogue(catalogue({
            "asset_path": "assets/phone-x-rev-a-front.png",
            "asset_sha256": "a" * 64,
        }))


def test_board_image_path_requires_image_dimensions():
    with pytest.raises(ValueError, match="asset_width"):
        validate_hardware_catalogue(catalogue({
            "asset_path": "assets/phone-x-rev-a-front.png",
            "asset_sha256": "a" * 64,
            "asset_side": "front",
        }))


@pytest.mark.parametrize("asset_path", [
    r"assets\\..\\outside.png",
    "assets/invalid\\x00name.png",
])
def test_board_image_path_rejects_ambiguous_path_characters(asset_path):
    with pytest.raises(ValueError, match="unsupported path characters"):
        validate_hardware_catalogue(catalogue({
            "asset_path": asset_path,
            "asset_sha256": "a" * 64,
            "asset_side": "front",
            "asset_width": 1200,
            "asset_height": 1800,
        }))


def test_board_image_path_accepts_safe_relative_path_and_digest():
    result = validate_hardware_catalogue(catalogue({
        "asset_path": "assets/phone-x-rev-a-front.png",
        "asset_sha256": "a" * 64,
        "asset_side": "front",
        "asset_width": 1200,
        "asset_height": 1800,
    }))
    assert result["boards"][0]["asset_path"] == "assets/phone-x-rev-a-front.png"
