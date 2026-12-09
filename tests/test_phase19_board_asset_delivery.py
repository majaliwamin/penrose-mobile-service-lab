""""Phase 19 secure local motherboard image delivery tests."""
import hashlib

import pytest

from app.services.diagnostics.board_asset_delivery import (
    BoardAssetUnavailable,
    load_verified_board_asset,
)


@pytest.fixture
def curated(tmp_path):
    root = tmp_path / "board_assets"
    root.mkdir()
    content = b"\\x89PNG\\r\\n\\x1a\\n" + b"verified-board-image"
    (root / "m13-front.png").write_bytes(content)
    digest = hashlib.sha256(content).hexdigest()
    catalogue = {
        "sources": [{
            "id": "source-m13", "title": "Curated reference", "publisher": "Internal",
            "url": "https://example.org/reference", "rights_basis": "owned",
            "verified": True, "rights_verified": True, "display_allowed": True,
        }],
        "boards": [{
            "id": "board-m13-rev1", "manufacturer": "Samsung", "model": "Galaxy M13",
            "variant": "SM-M135FU", "board_revision": "REV1", "identity_verified": True,
            "source_id": "source-m13",
            "assets": [{
                "side": "front", "path": "m13-front.png", "sha256": digest,
                "source_id": "source-m13", "asset_verified": True, "verified_by": "curator",
            }],
        }],
    }
    identity = {
        "manufacturer": {"value": "Samsung", "status": "detected"},
        "model": {"value": "Galaxy M13", "status": "detected"},
        "variant": {"value": "SM-M135FU", "status": "detected"},
        # Physical PCB revision is not emitted by Android detection; this fixture
        # represents a revision independently approved from physical evidence.
        "hardware_revision": {"value": "REV1", "status": "verified"},
    }
    return root, catalogue, identity


def test_verified_exact_board_asset_is_returned_as_data_uri(curated):
    root, catalogue, identity = curated
    result = load_verified_board_asset(
        catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
    )
    assert result["mime_type"] == "image/png"
    assert result["data_uri"].startswith("data:image/png;base64,")
    assert result["source"]["rights_basis"] == "owned"


def test_detected_but_not_independently_verified_revision_is_rejected(curated):
    root, catalogue, identity = curated
    identity["hardware_revision"]["status"] = "detected"
    with pytest.raises(BoardAssetUnavailable, match="independently approved physical PCB evidence"):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )


@pytest.mark.parametrize("side", ["", "both", "unknown", "../front"])
def test_invalid_layer_is_rejected(curated, side):
    root, catalogue, identity = curated
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", side, detected_identity=identity, asset_root=root
        )


def test_missing_board_is_rejected(curated):
    root, catalogue, identity = curated
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "other-board", "front", detected_identity=identity, asset_root=root
        )


def test_unverified_display_rights_are_rejected(curated):
    root, catalogue, identity = curated
    catalogue["sources"][0]["display_allowed"] = False
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )


def test_checksum_mismatch_is_rejected(curated):
    root, catalogue, identity = curated
    catalogue["boards"][0]["assets"][0]["sha256"] = "0" * 64
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )


def test_path_traversal_is_rejected(curated):
    root, catalogue, identity = curated
    catalogue["boards"][0]["assets"][0]["path"] = "../outside.png"
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )


def test_unapproved_file_type_is_rejected(curated):
    root, catalogue, identity = curated
    catalogue["boards"][0]["assets"][0]["path"] = "m13-front.svg"
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )


def test_asset_must_be_independently_verified(curated):
    root, catalogue, identity = curated
    catalogue["boards"][0]["assets"][0]["asset_verified"] = False
    with pytest.raises(BoardAssetUnavailable):
        load_verified_board_asset(
            catalogue, "board-m13-rev1", "front", detected_identity=identity, asset_root=root
        )
"