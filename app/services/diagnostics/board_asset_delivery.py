"""Secure, fail-closed delivery of curated local motherboard image assets."""
from __future__ import annotations

import base64
import hashlib
from pathlib import Path
from typing import Any

MAX_ASSET_BYTES = 12 * 1024 * 1024
_ALLOWED_TYPES = {
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".webp": ("image/webp", b"RIFF"),
}
_ALLOWED_RIGHTS = {"owned", "licensed", "redistribution_permitted", "public_domain"}


class BoardAssetUnavailable(ValueError):
    """Raised when an image is not safe and verified for display."""


def load_verified_board_asset(
    catalogue: dict[str, Any], board_id: str, side: str, *,
    detected_identity: dict[str, Any] | None, asset_root: str | Path
) -> dict[str, Any]:
    """Return an asset only when the server has detected the exact physical board identity."""
    if not isinstance(detected_identity, dict):
        raise BoardAssetUnavailable(
            "Image display is disabled until live device detection supplies the exact physical board revision."
        )
    detected = {}
    for field in ("manufacturer", "model", "variant", "hardware_revision"):
        value = detected_identity.get(field)
        expected_status = "verified" if field == "hardware_revision" else "detected"
        if not isinstance(value, dict) or value.get("status") != expected_status:
            evidence_label = "independently approved physical PCB evidence" if field == "hardware_revision" else "live device detection"
            raise BoardAssetUnavailable(
                f"{field.replace('_', ' ')} requires {evidence_label}; inferred or unverified values are not accepted."
            )
        if not isinstance(value.get("value"), str) or not value["value"].strip():
            raise BoardAssetUnavailable("The detected physical board identity is incomplete.")
        detected[field] = value["value"].strip()
    if side not in {"front", "back"}:
        raise BoardAssetUnavailable("A front or back board layer must be selected.")
    boards = catalogue.get("boards", [])
    board_matches = [board for board in boards if board.get("id") == board_id]
    if len(board_matches) != 1:
        raise BoardAssetUnavailable("No unique curated board reference matches this selection.")
    board = board_matches[0]
    for board_field, identity_field in (
        ("manufacturer", "manufacturer"), ("model", "model"),
        ("variant", "variant"), ("board_revision", "hardware_revision"),
    ):
        if str(board.get(board_field, "")).strip().casefold() != detected[identity_field].casefold():
            raise BoardAssetUnavailable("Curated board reference does not match the exact detected physical board identity.")
    if board.get("identity_verified") is not True:
        raise BoardAssetUnavailable("The exact physical board identity is not curator-verified.")
    sources = {source.get("id"): source for source in catalogue.get("sources", [])}
    assets = board.get("assets")
    if not isinstance(assets, list):
        raise BoardAssetUnavailable("No verified image asset is curated for this board.")
    matches = [asset for asset in assets if isinstance(asset, dict) and asset.get("side") == side]
    if len(matches) != 1:
        raise BoardAssetUnavailable("No unique verified image exists for this board layer.")
    record = matches[0]
    source = sources.get(record.get("source_id"))
    if not isinstance(source, dict):
        raise BoardAssetUnavailable("Board image provenance is missing.")
    if (source.get("verified") is not True or source.get("rights_verified") is not True
            or source.get("display_allowed") is not True
            or source.get("rights_basis") not in _ALLOWED_RIGHTS):
        raise BoardAssetUnavailable("Image display rights and source verification are required.")
    if record.get("asset_verified") is not True:
        raise BoardAssetUnavailable("The curated board image has not been independently verified.")
    if not isinstance(record.get("verified_by"), str) or not record["verified_by"].strip():
        raise BoardAssetUnavailable("The image verifier is not recorded.")
    expected = record.get("sha256")
    if not isinstance(expected, str) or len(expected) != 64 or any(
        char not in "0123456789abcdefABCDEF" for char in expected
    ):
        raise BoardAssetUnavailable("A valid SHA-256 checksum is required.")
    relative = record.get("path")
    if not isinstance(relative, str) or not relative or "\\" in relative:
        raise BoardAssetUnavailable("The curated asset path is invalid.")
    relative_path = Path(relative)
    if relative_path.is_absolute() or any(part in {"", ".", ".."} for part in relative_path.parts):
        raise BoardAssetUnavailable("The curated asset path is not permitted.")
    root = Path(asset_root).resolve()
    candidate = root / relative_path
    try:
        resolved = candidate.resolve(strict=True)
        if root not in resolved.parents or candidate.is_symlink() or not resolved.is_file():
            raise BoardAssetUnavailable("The board image path is outside the asset store.")
        size = resolved.stat().st_size
        if size <= 0 or size > MAX_ASSET_BYTES:
            raise BoardAssetUnavailable("The board image size is outside the permitted limit.")
        suffix = resolved.suffix.lower()
        if suffix not in _ALLOWED_TYPES:
            raise BoardAssetUnavailable("Only PNG, JPEG and WebP board images are supported.")
        mime, signature = _ALLOWED_TYPES[suffix]
        content = resolved.read_bytes()
    except (OSError, RuntimeError) as exc:
        raise BoardAssetUnavailable("The curated local board image is unavailable.") from exc
    if not content.startswith(signature):
        raise BoardAssetUnavailable("The board image file signature does not match its format.")
    if suffix == ".webp" and content[8:12] != b"WEBP":
        raise BoardAssetUnavailable("The WebP image signature is invalid.")
    digest = hashlib.sha256(content).hexdigest()
    if digest.casefold() != expected.casefold():
        raise BoardAssetUnavailable("The board image checksum does not match its curated record.")
    return {
        "board_id": board_id,
        "side": side,
        "mime_type": mime,
        "sha256": digest,
        "data_uri": f"data:{mime};base64,{base64.b64encode(content).decode('ascii')}",
        "source": {
            "title": source.get("title"),
            "publisher": source.get("publisher"),
            "url": source.get("url"),
            "rights_basis": source.get("rights_basis"),
            "verified_by": record["verified_by"],
        },
    }


__all__ = ["BoardAssetUnavailable", "load_verified_board_asset"]
