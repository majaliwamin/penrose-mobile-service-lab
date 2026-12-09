"""Fail-closed resolver for verified motherboard reference visuals.

No reference images or component coordinates are bundled by default. A board
visual is returned only when a curator supplies a provenance- and checksum-
verified local asset plus an exact model/variant/revision component map.
"""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any

UNAVAILABLE = "unavailable"
AVAILABLE = "available"
_REQUIRED_SOURCE_FIELDS = ("source_url", "source_title", "rights_basis", "verified_by")
_ALLOWED_RIGHTS = {"owned", "licensed", "redistribution_permitted", "public_domain"}


def _field(identity: dict[str, Any], name: str) -> tuple[Any, str]:
    value = identity.get(name)
    if isinstance(value, dict):
        return value.get("value"), str(value.get("status", "unavailable"))
    return value, "detected" if value not in (None, "") else "unavailable"


def _unavailable(reason: str, identity: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "status": UNAVAILABLE, "reason": reason,
        "device": {name: _field(identity or {}, name)[0] for name in
                   ("manufacturer", "model", "variant", "hardware_revision")},
        "image": None, "markers": [],
        "safety": {"generated_image": False, "user_image": False,
                   "guessed_coordinates": False, "hardware_fault_confirmed": False},
    }


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def resolve_board_visualization(identity: dict[str, Any],
                                finding_codes: list[str] | tuple[str, ...] = (),
                                *, registry: list[dict[str, Any]] | tuple[dict[str, Any], ...] = (),
                                asset_root: str | Path = ".") -> dict[str, Any]:
    """Resolve an exact board visual and evidence-linked markers, otherwise fail closed."""
    if not isinstance(identity, dict):
        return _unavailable("Detected device identity is missing.")
    required = ("manufacturer", "model", "variant", "hardware_revision")
    detected_values = {}
    for name in required:
        value, status = _field(identity, name)
        expected_status = "verified" if name == "hardware_revision" else "detected"
        if status != expected_status or not isinstance(value, str) or not value.strip():
            requirement = "independently approved physical PCB evidence" if name == "hardware_revision" else "live device detection"
            return _unavailable(
                f"Exact {name.replace('_', ' ')} requires {requirement}; inferred or missing identity is not accepted.",
                identity,
            )
        detected_values[name] = value.strip()

    matches = [item for item in registry if all(
        item.get(key) == detected_values[field] for key, field in (
            ("manufacturer", "manufacturer"), ("model", "model"),
            ("variant", "variant"), ("board_revision", "hardware_revision")))]
    if len(matches) != 1:
        return _unavailable(
            "No unique verified motherboard reference exists for this exact model, variant and board revision.",
            identity,
        )

    reference = matches[0]
    if not all(reference.get(key) for key in _REQUIRED_SOURCE_FIELDS):
        return _unavailable("Board reference provenance is incomplete.", identity)
    if reference.get("rights_basis") not in _ALLOWED_RIGHTS:
        return _unavailable("Board image display rights are not verified.", identity)
    if reference.get("source_verified") is not True or reference.get("board_map_verified") is not True:
        return _unavailable("Board image source and component map must both be curator-verified.", identity)
    source_url = str(reference["source_url"])
    if not source_url.startswith("https://"):
        return _unavailable("Board reference provenance must use an HTTPS source.", identity)

    relative_asset = reference.get("asset_path")
    expected_hash = str(reference.get("asset_sha256", "")).lower()
    if not relative_asset or len(expected_hash) != 64:
        return _unavailable("Verified local image asset and SHA-256 checksum are required.", identity)
    root = Path(asset_root).resolve()
    asset = (root / relative_asset).resolve()
    if root not in asset.parents or not asset.is_file():
        return _unavailable("Verified board image asset is not available locally.", identity)
    try:
        actual_hash = _sha256(asset)
    except OSError:
        return _unavailable("Board image asset could not be read.", identity)
    if actual_hash != expected_hash:
        return _unavailable("Board image checksum does not match its curated reference.", identity)

    codes = set(finding_codes or ())
    markers = []
    components = reference.get("components")
    if not isinstance(components, list):
        return _unavailable("Verified component map is missing.", identity)
    for component in components:
        if not isinstance(component, dict) or not component.get("fault_codes"):
            continue
        matched_codes = codes.intersection(component["fault_codes"])
        if not matched_codes:
            continue
        x, y, radius = component.get("x"), component.get("y"), component.get("radius")
        if any(not isinstance(value, (int, float)) or isinstance(value, bool)
               for value in (x, y, radius)):
            continue
        if not (0 <= x <= 1 and 0 <= y <= 1 and 0 < radius <= 0.25):
            continue
        if not component.get("name") or not component.get("map_evidence_ref"):
            continue
        markers.append({
            "component": component["name"], "circuit": component.get("circuit"),
            "x": float(x), "y": float(y), "radius": float(radius),
            "side": component.get("side", reference.get("side", "unknown")),
            "finding_codes": sorted(matched_codes),
            "map_evidence_ref": component["map_evidence_ref"],
            "interpretation": "suspected_area_for_technician_inspection",
        })

    return {
        "status": AVAILABLE,
        "reason": None if markers else
                  "Exact board reference is verified, but no finding has a verified component-location mapping.",
        "device": {"manufacturer": detected_values["manufacturer"],
                   "model": detected_values["model"], "variant": detected_values["variant"],
                   "board_revision": detected_values["hardware_revision"]},
        "image": {"asset_path": str(relative_asset), "sha256": actual_hash,
                  "side": reference.get("side", "unknown"), "source_url": source_url,
                  "source_title": reference["source_title"], "rights_basis": reference["rights_basis"],
                  "verified_by": reference["verified_by"]},
        "markers": markers,
        "safety": {"generated_image": False, "user_image": False,
                   "guessed_coordinates": False, "hardware_fault_confirmed": False},
    }


__all__ = ["AVAILABLE", "UNAVAILABLE", "resolve_board_visualization"]
