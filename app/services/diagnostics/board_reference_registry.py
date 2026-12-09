"""Load and validate the curated, rights-cleared motherboard reference registry.

The registry contains metadata only; real image assets are added separately after
source, display rights, exact board revision and component maps are verified.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

_ALLOWED_RIGHTS = {"owned", "licensed", "redistribution_permitted", "public_domain"}
_REQUIRED = {
    "manufacturer", "model", "variant", "board_revision", "asset_path",
    "asset_sha256", "side", "source_url", "source_title", "rights_basis",
    "verified_by", "source_verified", "board_map_verified", "components",
}
_HASH_RE = re.compile(r"^[0-9a-f]{64}$")


def validate_board_reference_registry(payload: Any) -> list[dict[str, Any]]:
    """Validate registry metadata; reject the whole file on malformed entries."""
    if not isinstance(payload, dict) or payload.get("schema_version") != 1:
        raise ValueError("Board reference registry must use schema_version 1.")
    references = payload.get("references")
    if not isinstance(references, list):
        raise ValueError("Board reference registry 'references' must be a list.")

    seen: set[tuple[str, str, str, str]] = set()
    validated: list[dict[str, Any]] = []
    for index, entry in enumerate(references):
        prefix = f"references[{index}]"
        if not isinstance(entry, dict):
            raise ValueError(f"{prefix} must be an object.")
        missing = sorted(key for key in _REQUIRED if key not in entry)
        if missing:
            raise ValueError(f"{prefix} is missing required fields: {', '.join(missing)}.")
        for key in ("manufacturer", "model", "variant", "board_revision",
                    "asset_path", "source_title", "verified_by"):
            if not isinstance(entry[key], str) or not entry[key].strip():
                raise ValueError(f"{prefix}.{key} must be a non-empty string.")
        identity = tuple(entry[key].strip() for key in
                         ("manufacturer", "model", "variant", "board_revision"))
        if identity in seen:
            raise ValueError(f"{prefix} duplicates an exact device/board identity.")
        seen.add(identity)

        parsed_url = urlparse(str(entry["source_url"]))
        if parsed_url.scheme != "https" or not parsed_url.netloc:
            raise ValueError(f"{prefix}.source_url must be an HTTPS URL.")
        if entry["rights_basis"] not in _ALLOWED_RIGHTS:
            raise ValueError(f"{prefix}.rights_basis is not an approved rights basis.")
        if entry["source_verified"] is not True or entry["board_map_verified"] is not True:
            raise ValueError(f"{prefix} source and board map must be curator-verified.")
        if not _HASH_RE.fullmatch(str(entry["asset_sha256"]).lower()):
            raise ValueError(f"{prefix}.asset_sha256 must be a 64-character SHA-256 hex digest.")
        if not isinstance(entry["components"], list):
            raise ValueError(f"{prefix}.components must be a list.")
        for component_index, component in enumerate(entry["components"]):
            cp = f"{prefix}.components[{component_index}]"
            if not isinstance(component, dict):
                raise ValueError(f"{cp} must be an object.")
            for key in ("name", "map_evidence_ref"):
                if not isinstance(component.get(key), str) or not component[key].strip():
                    raise ValueError(f"{cp}.{key} must be a non-empty evidence-backed string.")
            codes = component.get("fault_codes")
            if not isinstance(codes, list) or not codes or not all(
                isinstance(code, str) and code.strip() for code in codes
            ):
                raise ValueError(f"{cp}.fault_codes must contain non-empty strings.")
            for key in ("x", "y", "radius"):
                value = component.get(key)
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise ValueError(f"{cp}.{key} must be numeric.")
            if not (0 <= component["x"] <= 1 and 0 <= component["y"] <= 1
                    and 0 < component["radius"] <= 0.25):
                raise ValueError(f"{cp} coordinates or radius are outside normalized bounds.")
        validated.append(dict(entry))
    return validated


def load_board_reference_registry(path: str | Path) -> list[dict[str, Any]]:
    """Read and validate a UTF-8 JSON registry. Missing files fail closed."""
    registry_path = Path(path)
    with registry_path.open("r", encoding="utf-8") as stream:
        payload = json.load(stream)
    return validate_board_reference_registry(payload)


__all__ = ["load_board_reference_registry", "validate_board_reference_registry"]
