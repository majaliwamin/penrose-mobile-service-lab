"""Validated, provenance-preserving electrical instrument evidence.

This module records measurements; it does not diagnose components or invent
reference limits. A measurement is comparable only to a reference for the same
device model and independently verified physical board revision.
"""

# ruff: noqa: I001
from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from datetime import datetime
from typing import Any


METRICS: dict[str, dict[str, Any]] = {
    "voltage": {"units": {"V", "mV"}, "domain": "electrical"},
    "current": {"units": {"A", "mA", "uA"}, "domain": "electrical"},
    "resistance": {"units": {"ohm", "kohm", "Mohm"}, "domain": "electrical"},
    "diode_drop": {"units": {"V", "mV"}, "domain": "electrical"},
    "temperature": {"units": {"degC"}, "domain": "thermal"},
    "frequency": {"units": {"Hz", "kHz", "MHz"}, "domain": "signal"},
}
SOURCE_TYPES = {"instrument", "technician"}
CALIBRATION_STATES = {"current", "expired", "unknown", "not_applicable"}
PROTOCOL_STATES = {"validated", "unsupported", "unverified", "not_applicable"}


def _required_text(value: Any, field_name: str, limit: int = 240) -> str:
    text = str(value or "").strip()
    if not text or len(text) > limit:
        raise ValueError(f"{field_name} is required and must be at most {limit} characters")
    return text


def _timestamp(value: Any) -> str:
    raw = _required_text(value, "observed_at", 80)
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))  # noqa: FURB162
    except ValueError as exc:
        raise ValueError("observed_at must be an ISO-8601 timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("observed_at must include a timezone")
    return parsed.isoformat()


@dataclass(frozen=True)
class InstrumentEvidence:
    evidence_id: str
    metric: str
    value: float
    unit: str
    source_type: str
    source_id: str
    source_protocol_status: str
    observed_at: str
    operator: str
    evidence_reference: str
    manufacturer: str
    model: str
    physical_board_revision: str
    physical_board_revision_status: str
    pcb_verification_record_id: int | None
    calibration_status: str
    calibration_due_at: str | None = None
    uncertainty: float | None = None
    conditions: dict[str, Any] | None = None
    notes: str | None = None

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def validate_instrument_evidence(payload: dict[str, Any]) -> InstrumentEvidence:
    """Validate a real reading's provenance and context without interpreting it."""
    if not isinstance(payload, dict):
        raise TypeError("instrument evidence must be an object")
    metric = _required_text(payload.get("metric"), "metric", 60).lower()
    if metric not in METRICS:
        raise ValueError(f"unsupported metric: {metric}")
    unit = _required_text(payload.get("unit"), "unit", 20)
    if unit not in METRICS[metric]["units"]:
        raise ValueError(f"{metric} does not support unit {unit}")

    try:
        value = float(payload.get("value"))
    except (TypeError, ValueError) as exc:
        raise ValueError("value must be numeric") from exc
    if not math.isfinite(value):
        raise ValueError("value must be finite")

    source_type = _required_text(payload.get("source_type"), "source_type", 30).lower()
    if source_type not in SOURCE_TYPES:
        raise ValueError("source_type must be instrument or technician")
    protocol = _required_text(payload.get("source_protocol_status"), "source_protocol_status", 30).lower()
    if protocol not in PROTOCOL_STATES:
        raise ValueError("unsupported source_protocol_status")
    if source_type == "instrument" and protocol != "validated":
        raise ValueError("instrument readings require a validated read protocol; use technician for manual entry")

    board_status = _required_text(
        payload.get("physical_board_revision_status"), "physical_board_revision_status", 40
    ).lower()
    if board_status not in {"independently_verified", "technician_reported", "unknown"}:
        raise ValueError("invalid physical_board_revision_status")
    board_record_id = payload.get("pcb_verification_record_id")
    if board_status == "independently_verified":
        try:
            board_record_id = int(board_record_id)
        except (TypeError, ValueError) as exc:
            raise ValueError("an approved PCB verification record ID is required for independently verified revisions") from exc
        if board_record_id < 1:
            raise ValueError("pcb_verification_record_id must be positive")
    elif board_record_id is not None:
        raise ValueError("PCB verification record ID is only valid for independently verified revisions")

    calibration = _required_text(payload.get("calibration_status"), "calibration_status", 30).lower()
    if calibration not in CALIBRATION_STATES:
        raise ValueError("unsupported calibration_status")
    uncertainty = payload.get("uncertainty")
    if uncertainty is not None:
        try:
            uncertainty = float(uncertainty)
        except (TypeError, ValueError) as exc:
            raise ValueError("uncertainty must be numeric") from exc
        if not math.isfinite(uncertainty) or uncertainty < 0:
            raise ValueError("uncertainty must be finite and non-negative")

    conditions = payload.get("conditions")
    if conditions is not None and not isinstance(conditions, dict):
        raise TypeError("conditions must be an object")
    notes = payload.get("notes")
    if notes is not None:
        notes = str(notes).strip()[:1000] or None

    calibration_due = payload.get("calibration_due_at")
    if calibration_due:
        calibration_due = _timestamp(calibration_due)

    return InstrumentEvidence(
        evidence_id=_required_text(payload.get("evidence_id"), "evidence_id", 120),
        metric=metric,
        value=value,
        unit=unit,
        source_type=source_type,
        source_id=_required_text(payload.get("source_id"), "source_id", 180),
        source_protocol_status=protocol,
        observed_at=_timestamp(payload.get("observed_at")),
        operator=_required_text(payload.get("operator"), "operator", 120),
        evidence_reference=_required_text(payload.get("evidence_reference"), "evidence_reference", 500),
        manufacturer=_required_text(payload.get("manufacturer"), "manufacturer", 100),
        model=_required_text(payload.get("model"), "model", 120),
        physical_board_revision=_required_text(payload.get("physical_board_revision"), "physical_board_revision", 120),
        physical_board_revision_status=board_status,
        pcb_verification_record_id=board_record_id,
        calibration_status=calibration,
        calibration_due_at=calibration_due,
        uncertainty=uncertainty,
        conditions=conditions,
        notes=notes,
    )


def compare_to_reference(
    observation: InstrumentEvidence | dict[str, Any],
    reference: dict[str, Any] | None,
) -> dict[str, Any]:
    """Return arithmetic comparison only when identity and test context match.

    This deliberately emits no pass/fail or component diagnosis. Reference
    provenance and test conditions must be explicitly supplied and compatible.
    """
    item = observation.to_dict() if isinstance(observation, InstrumentEvidence) else observation
    if not isinstance(item, dict):
        raise TypeError("observation must be an evidence object")
    if not isinstance(reference, dict):
        return {"status": "unavailable", "reason": "No reference record was supplied."}

    identity_fields = ("manufacturer", "model", "physical_board_revision", "metric", "unit")
    missing = [key for key in identity_fields if not str(reference.get(key, "")).strip()]
    if missing:
        return {"status": "insufficient_context", "reason": "Reference identity and measurement fields are required.",
                "missing_fields": missing}
    if item.get("physical_board_revision_status") != "independently_verified" or reference.get("physical_board_revision_status") != "independently_verified":
        return {"status": "insufficient_identity_verification",
                "reason": "Both observed and reference PCB revisions must be independently verified."}
    mismatches = [key for key in identity_fields if
                  str(item.get(key, "")).strip().casefold() !=
                  str(reference.get(key, "")).strip().casefold()]
    if mismatches:
        return {"status": "not_comparable", "reason": "Reference identity or measurement units do not match.",
                "mismatched_fields": mismatches}

    ref_source = str(reference.get("source") or "").strip()
    ref_id = str(reference.get("reference_id") or "").strip()
    if not ref_source or not ref_id:
        return {"status": "unavailable", "reason": "Reference provenance is incomplete."}
    if not isinstance(item.get("conditions"), dict) or not isinstance(reference.get("conditions"), dict):
        return {"status": "insufficient_context", "reason": "Observed and reference test conditions are required."}
    if item["conditions"] != reference["conditions"]:
        return {"status": "not_comparable", "reason": "Test conditions differ from the reference."}
    try:
        ref_value = float(reference.get("value"))
        observed = float(item.get("value"))
    except (TypeError, ValueError):
        return {"status": "unavailable", "reason": "Observation or reference value is not numeric."}
    if not math.isfinite(ref_value) or not math.isfinite(observed):
        return {"status": "unavailable", "reason": "Observation or reference value is not finite."}

    difference = observed - ref_value
    return {
        "status": "comparable",
        "observed_value": observed,
        "reference_value": ref_value,
        "difference": difference,
        "percent_difference": (difference / abs(ref_value) * 100) if ref_value != 0 else None,
        "reference_id": ref_id,
        "reference_source": ref_source,
        "interpretation": "Arithmetic comparison only; no diagnostic threshold or component fault is inferred.",
    }


__all__ = ["METRICS", "InstrumentEvidence", "compare_to_reference", "validate_instrument_evidence"]
