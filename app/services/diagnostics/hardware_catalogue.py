"""Validated, provenance-aware hardware intelligence catalogue.

This module stores structured metadata for schematics, boardviews, components,
nets, test points, repair cases and measurements. It deliberately does not
download third-party material, execute repair actions, or infer board geometry.
"""
from __future__ import annotations

import re
from typing import Any
from urllib.parse import urlparse

SCHEMA_VERSION = 1
ALLOWED_RIGHTS = {"owned", "licensed", "redistribution_permitted", "public_domain"}
ALLOWED_SIDES = {"front", "back", "both", "unknown"}
ALLOWED_REFERENCE_TYPES = {"schematic", "boardview", "datasheet", "service_manual", "repair_case"}
ALLOWED_MEASUREMENT_KINDS = {"voltage", "resistance", "diode_mode", "current", "continuity", "temperature"}
_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._:-]{1,127}$")


def _require_list(payload: dict[str, Any], key: str) -> list[Any]:
    value = payload.get(key, [])
    if not isinstance(value, list):
        raise TypeError(f"{key} must be a list.")
    return value


def _require_text(record: dict[str, Any], key: str, prefix: str) -> str:
    value = record.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{prefix}.{key} must be a non-empty string.")
    return value.strip()


def _validate_ids(records: list[Any], collection: str) -> dict[str, dict[str, Any]]:
    indexed: dict[str, dict[str, Any]] = {}
    for index, record in enumerate(records):
        prefix = f"{collection}[{index}]"
        if not isinstance(record, dict):
            raise TypeError(f"{prefix} must be an object.")
        identifier = _require_text(record, "id", prefix)
        if not _ID_RE.fullmatch(identifier):
            raise ValueError(f"{prefix}.id contains unsupported characters.")
        if identifier in indexed:
            raise ValueError(f"{prefix}.id duplicates {identifier}.")
        indexed[identifier] = record
    return indexed


def _validate_source(source: dict[str, Any], prefix: str) -> None:
    _require_text(source, "title", prefix)
    _require_text(source, "publisher", prefix)
    _require_text(source, "verified_by", prefix)
    url = _require_text(source, "url", prefix)
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc:
        raise ValueError(f"{prefix}.url must be an HTTPS URL.")
    if source.get("rights_basis") not in ALLOWED_RIGHTS:
        raise ValueError(f"{prefix}.rights_basis is not an approved rights basis.")
    if source.get("verified") is not True or source.get("rights_verified") is not True:
        raise ValueError(f"{prefix} requires independent source and rights verification.")
    if source.get("display_allowed") is not True:
        raise ValueError(f"{prefix}.display_allowed must be explicitly true.")
    if source.get("content_hash") is not None and not re.fullmatch(
        r"[0-9a-fA-F]{64}", str(source["content_hash"])
    ):
        raise ValueError(f"{prefix}.content_hash must be a SHA-256 hex digest.")


def validate_hardware_catalogue(payload: Any) -> dict[str, list[dict[str, Any]]]:
    """Validate the catalogue and all cross-references; an empty catalogue is valid."""
    if not isinstance(payload, dict):
        raise TypeError("Hardware catalogue must be an object.")
    if payload.get("schema_version") != SCHEMA_VERSION:
        raise ValueError(f"Hardware catalogue must use schema_version {SCHEMA_VERSION}.")

    collection_names = (
        "sources", "boards", "components", "nets", "test_points",
        "repair_cases", "measurements",
    )
    collections = {name: _require_list(payload, name) for name in collection_names}
    indexed = {name: _validate_ids(records, name) for name, records in collections.items()}

    for index, source in enumerate(collections["sources"]):
        _validate_source(source, f"sources[{index}]")
        if source.get("reference_type") not in ALLOWED_REFERENCE_TYPES:
            raise ValueError(f"sources[{index}].reference_type is unsupported.")

    board_identities: set[tuple[str, str, str, str]] = set()
    for index, board in enumerate(collections["boards"]):
        prefix = f"boards[{index}]"
        for key in ("manufacturer", "model", "variant", "board_revision", "source_id"):
            _require_text(board, key, prefix)
        identity = tuple(board[key].strip().casefold() for key in
                         ("manufacturer", "model", "variant", "board_revision"))
        if identity in board_identities:
            raise ValueError(f"{prefix} duplicates an exact board identity.")
        board_identities.add(identity)
        if board["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix}.source_id references an unknown source.")
        if board.get("identity_verified") is not True:
            raise ValueError(f"{prefix}.identity_verified must be true.")
        if board.get("asset_path") is not None:
            asset_path = board["asset_path"]
            if not isinstance(asset_path, str) or not asset_path.strip():
                raise TypeError(f"{prefix}.asset_path must be a non-empty relative path.")
            if "\\" in asset_path or "\x00" in asset_path:
                raise ValueError(f"{prefix}.asset_path contains unsupported path characters.")
            from pathlib import PurePosixPath
            relative = PurePosixPath(asset_path)
            if relative.is_absolute() or any(part in {"", ".", ".."} for part in relative.parts):
                raise ValueError(f"{prefix}.asset_path must stay inside the catalogue asset directory.")
            if not board.get("asset_sha256"):
                raise ValueError(f"{prefix}.asset_sha256 is required when an asset_path is supplied.")
            if board.get("asset_side") not in {"front", "back"}:
                raise ValueError(f"{prefix}.asset_side must be front or back when an asset_path is supplied.")
            for dimension in ("asset_width", "asset_height"):
                value = board.get(dimension)
                if not isinstance(value, int) or isinstance(value, bool) or not 1 <= value <= 20000:
                    raise ValueError(f"{prefix}.{dimension} must be an integer from 1 to 20000.")
        elif board.get("asset_side") is not None:
            raise ValueError(f"{prefix}.asset_side requires an asset_path.")
        if board.get("asset_sha256") is not None and not re.fullmatch(
            r"[0-9a-fA-F]{64}", str(board["asset_sha256"])
        ):
            raise ValueError(f"{prefix}.asset_sha256 must be a SHA-256 hex digest.")

    for index, component in enumerate(collections["components"]):
        prefix = f"components[{index}]"
        for key in ("board_id", "name", "source_id", "map_evidence_ref"):
            _require_text(component, key, prefix)
        if component["board_id"] not in indexed["boards"]:
            raise ValueError(f"{prefix}.board_id references an unknown board.")
        if component["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix}.source_id references an unknown source.")
        side = component.get("side", "unknown")
        if side not in ALLOWED_SIDES:
            raise ValueError(f"{prefix}.side is unsupported.")
        has_coordinates = any(key in component for key in ("x", "y", "radius"))
        if has_coordinates:
            if component.get("map_verified") is not True:
                raise ValueError(f"{prefix} coordinates require map_verified=true.")
            for key in ("x", "y", "radius"):
                value = component.get(key)
                if not isinstance(value, (int, float)) or isinstance(value, bool):
                    raise TypeError(f"{prefix}.{key} must be numeric.")
            if not (0 <= component["x"] <= 1 and 0 <= component["y"] <= 1
                    and 0 < component["radius"] <= 0.25):
                raise ValueError(f"{prefix} coordinates are outside normalized bounds.")

    for index, net in enumerate(collections["nets"]):
        prefix = f"nets[{index}]"
        _require_text(net, "board_id", prefix)
        _require_text(net, "name", prefix)
        _require_text(net, "source_id", prefix)
        if net["board_id"] not in indexed["boards"] or net["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix} references an unknown board or source.")
        endpoints = net.get("component_ids")
        if not isinstance(endpoints, list) or not endpoints:
            raise ValueError(f"{prefix}.component_ids must be a non-empty list.")
        if any(not isinstance(component_id, str) or component_id not in indexed["components"]
               for component_id in endpoints):
            raise ValueError(f"{prefix}.component_ids contains an unknown component.")
        if any(indexed["components"][component_id]["board_id"] != net["board_id"]
               for component_id in endpoints):
            raise ValueError(f"{prefix} endpoints must belong to the same exact board.")

    for index, point in enumerate(collections["test_points"]):
        prefix = f"test_points[{index}]"
        for key in ("board_id", "name", "source_id", "evidence_ref"):
            _require_text(point, key, prefix)
        if point["board_id"] not in indexed["boards"] or point["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix} references an unknown board or source.")
        if point.get("component_id") is not None:
            component_id = point["component_id"]
            if not isinstance(component_id, str) or component_id not in indexed["components"]:
                raise ValueError(f"{prefix}.component_id references an unknown component.")
            if indexed["components"][component_id]["board_id"] != point["board_id"]:
                raise ValueError(f"{prefix}.component_id belongs to another board.")
        if point.get("net_id") is not None:
            net_id = point["net_id"]
            if not isinstance(net_id, str) or net_id not in indexed["nets"]:
                raise ValueError(f"{prefix}.net_id references an unknown net.")
            if indexed["nets"][net_id]["board_id"] != point["board_id"]:
                raise ValueError(f"{prefix}.net_id belongs to another board.")
        if point.get("component_id") is None and point.get("net_id") is None:
            raise ValueError(f"{prefix} must reference a component or net.")
        if point.get("measurement_kinds") is not None:
            kinds = point["measurement_kinds"]
            if not isinstance(kinds, list) or not kinds or any(
                kind not in ALLOWED_MEASUREMENT_KINDS for kind in kinds
            ):
                raise ValueError(f"{prefix}.measurement_kinds contains unsupported values.")

    for index, case in enumerate(collections["repair_cases"]):
        prefix = f"repair_cases[{index}]"
        for key in ("board_id", "title", "source_id", "evidence_ref", "outcome"):
            _require_text(case, key, prefix)
        if case["board_id"] not in indexed["boards"] or case["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix} references an unknown board or source.")
        symptoms = case.get("symptoms")
        observations = case.get("observations")
        if not isinstance(symptoms, list) or not symptoms or not all(
            isinstance(item, str) and item.strip() for item in symptoms
        ):
            raise ValueError(f"{prefix}.symptoms must contain documented symptom strings.")
        if not isinstance(observations, list) or not observations or not all(
            isinstance(item, str) and item.strip() for item in observations
        ):
            raise ValueError(f"{prefix}.observations must contain documented evidence strings.")
        if case.get("verification_status") not in {"verified", "unverified"}:
            raise ValueError(f"{prefix}.verification_status must be verified or unverified.")
        if case.get("verification_status") == "verified" and case.get("outcome_evidence_ref") is None:
            raise ValueError(f"{prefix} verified outcomes require outcome_evidence_ref.")

    for index, measurement in enumerate(collections["measurements"]):
        prefix = f"measurements[{index}]"
        for key in ("test_point_id", "kind", "condition", "source_id", "evidence_ref"):
            _require_text(measurement, key, prefix)
        if measurement["test_point_id"] not in indexed["test_points"]:
            raise ValueError(f"{prefix}.test_point_id references an unknown test point.")
        if measurement["source_id"] not in indexed["sources"]:
            raise ValueError(f"{prefix}.source_id references an unknown source.")
        if measurement["kind"] not in ALLOWED_MEASUREMENT_KINDS:
            raise ValueError(f"{prefix}.kind is unsupported.")
        if measurement.get("value") is not None and (
            not isinstance(measurement["value"], (int, float))
            or isinstance(measurement["value"], bool)
        ):
            raise TypeError(f"{prefix}.value must be numeric when supplied.")
        if measurement.get("unit") is not None and not isinstance(measurement["unit"], str):
            raise TypeError(f"{prefix}.unit must be a string when supplied.")

    return {name: [dict(record) for record in records] for name, records in collections.items()}


__all__ = ["validate_hardware_catalogue"]
