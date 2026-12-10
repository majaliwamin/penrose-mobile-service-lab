"""Persistent workshop instrument registry and measurement history."""
import json
from datetime import UTC, datetime

from app.core.audit import AuditService
from app.core.config import db_path as default_db_path
from app.core.database import get_session, init_db, session_scope
from app.models.diagnostics import DiagnosticSession, RepairRecord
from app.models.instruments import DiagnosticInstrument, InstrumentMeasurement
from app.services.diagnostics.instrument_evidence import validate_instrument_evidence
from app.services.diagnostics.physical_pcb_verification import (
    PhysicalPCBVerificationService,
)
from app.services.diagnostics.redaction import (
    mask_identifier,
    redact_text,
    redact_value,
)


def _json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _text(value, name, limit=180):
    result = str(value or "").strip()
    if not result or len(result) > limit:
        raise ValueError(f"{name} is required and must be at most {limit} characters")
    return result


def _positive_int(value, name):
    try:
        result = int(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{name} must be a positive integer") from exc
    if result < 1:
        raise ValueError(f"{name} must be a positive integer")
    return result


class InstrumentWorkspaceService:
    """Persists workshop assets and evidence; it never probes hardware."""

    def __init__(self, db_path=None):
        self.db_path = db_path or default_db_path()
        init_db(self.db_path)
        self.audit = AuditService(self.db_path)

    def register_instrument(self, payload, actor="local-technician"):
        if not isinstance(payload, dict):
            raise TypeError("instrument must be an object")
        instrument_id = _text(payload.get("instrument_id"), "instrument_id")
        kind = _text(payload.get("kind"), "kind", 60).lower()
        manufacturer = _text(payload.get("manufacturer"), "manufacturer", 120)
        model = _text(payload.get("model"), "model", 160)
        protocol = str(payload.get("protocol_status") or "unsupported").lower()
        calibration = str(payload.get("calibration_status") or "unknown").lower()
        if protocol not in {"unsupported", "unverified", "validated", "not_applicable"}:
            raise ValueError("invalid protocol_status")
        if protocol == "validated":
            raise ValueError("protocol validation cannot be self-declared during registration; it requires a validated adapter implementation")
        if calibration not in {"unknown", "current", "expired", "not_applicable"}:
            raise ValueError("invalid calibration_status")
        metadata = payload.get("metadata") or {}
        if not isinstance(metadata, dict):
            raise TypeError("metadata must be an object")
        serial_masked = payload.get("serial_masked")
        if serial_masked:
            serial_masked = mask_identifier(_text(serial_masked, "serial_masked", 80))
        # Registry creation is an administrative record, not proof of connection.
        with session_scope(self.db_path) as session:
            if session.query(DiagnosticInstrument).filter_by(instrument_id=instrument_id).first():
                raise ValueError("instrument_id is already registered")
            row = DiagnosticInstrument(
                instrument_id=instrument_id, kind=kind, manufacturer=manufacturer,
                model=model, serial_masked=serial_masked,
                status="registered", protocol_status=protocol,
                calibration_status=calibration,
                calibration_due_at=payload.get("calibration_due_at"),
                metadata_json=_json(redact_value(metadata)),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self.audit.record("diagnostics.instrument_registered", "diagnostic_instrument",
                          result["id"], actor=actor, instrument_id=instrument_id)
        return result

    def list_instruments(self, status=None, limit=100):
        limit = max(1, min(int(limit), 500))
        with get_session(self.db_path) as session:
            query = session.query(DiagnosticInstrument)
            if status:
                query = query.filter_by(status=status)
            rows = query.order_by(DiagnosticInstrument.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def retire_instrument(self, instrument_record_id, actor="local-technician", reason=None):
        with session_scope(self.db_path) as session:
            row = session.get(DiagnosticInstrument, instrument_record_id)
            if row is None:
                raise ValueError("instrument record was not found")
            row.status = "retired"
            row.updated_at = datetime.now(UTC)
            result = row.to_dict()
        self.audit.record("diagnostics.instrument_retired", "diagnostic_instrument",
                          instrument_record_id, actor=actor, reason=str(reason or "")[:500])
        return result

    def record_measurement(self, payload, actor="local-technician"):
        if not isinstance(payload, dict):
            raise TypeError("measurement must be an object")
        evidence_payload = payload.get("evidence", payload)
        evidence = validate_instrument_evidence(evidence_payload)
        if evidence.physical_board_revision_status == "independently_verified":
            verification = PhysicalPCBVerificationService(self.db_path).get(
                evidence.pcb_verification_record_id
            )
            if verification.get("status") != "approved":
                raise ValueError("PCB verification record is not independently approved")
            expected = {
                "manufacturer": evidence.manufacturer,
                "model": evidence.model,
                "board_revision": evidence.physical_board_revision,
            }
            mismatches = [key for key, value in expected.items()
                          if str(verification.get(key, "")).casefold() != str(value).casefold()]
            if mismatches:
                raise ValueError("approved PCB verification record does not match the measurement identity")
        instrument_record_id = _positive_int(payload.get("instrument_record_id"), "instrument_record_id")
        diagnostic_session_id = payload.get("diagnostic_session_id")
        repair_record_id = payload.get("repair_record_id")
        if diagnostic_session_id is None and repair_record_id is None:
            raise ValueError("diagnostic_session_id or repair_record_id is required")
        with session_scope(self.db_path) as session:
            instrument = session.get(DiagnosticInstrument, instrument_record_id)
            if instrument is None or instrument.status != "registered":
                raise ValueError("registered active instrument was not found")
            if evidence.source_id != instrument.instrument_id:
                raise ValueError("evidence source_id must match the registered instrument_id")
            if (
                evidence.source_type == "instrument"
                and (
                    instrument.protocol_status != "validated"
                    or evidence.source_protocol_status != "validated"
                )
            ):
                raise ValueError("instrument protocol must be validated in both registry and evidence")
            if diagnostic_session_id is not None:
                diagnostic_session_id = _positive_int(diagnostic_session_id, "diagnostic_session_id")
                if session.get(DiagnosticSession, diagnostic_session_id) is None:
                    raise ValueError("diagnostic session was not found")
            if repair_record_id is not None:
                repair_record_id = _positive_int(repair_record_id, "repair_record_id")
                if session.get(RepairRecord, repair_record_id) is None:
                    raise ValueError("repair record was not found")
            if session.query(InstrumentMeasurement).filter_by(evidence_id=evidence.evidence_id).first():
                raise ValueError("evidence_id has already been recorded")
            item = evidence.to_dict()
            item["operator"] = redact_text(item.get("operator"))
            item["evidence_reference"] = redact_text(item.get("evidence_reference"))
            item["notes"] = redact_text(item.get("notes")) if item.get("notes") else None
            row = InstrumentMeasurement(
                instrument_record_id=instrument_record_id,
                diagnostic_session_id=diagnostic_session_id,
                repair_record_id=repair_record_id,
                evidence_id=evidence.evidence_id, metric=evidence.metric,
                value=str(evidence.value), unit=evidence.unit,
                source_type=evidence.source_type,
                protocol_status=evidence.source_protocol_status,
                observed_at=evidence.observed_at, actor=_text(actor, "actor", 120),
                evidence_json=_json(item),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self.audit.record("diagnostics.instrument_measurement_recorded",
                          "instrument_measurement", result["id"], actor=actor,
                          instrument_record_id=instrument_record_id,
                          evidence_id=evidence.evidence_id)
        return result

    def list_measurements(self, instrument_record_id=None, diagnostic_session_id=None,
                          repair_record_id=None, metric=None, limit=100):
        limit = max(1, min(int(limit), 500))
        with get_session(self.db_path) as session:
            query = session.query(InstrumentMeasurement)
            if instrument_record_id is not None:
                query = query.filter_by(instrument_record_id=int(instrument_record_id))
            if diagnostic_session_id is not None:
                query = query.filter_by(diagnostic_session_id=int(diagnostic_session_id))
            if repair_record_id is not None:
                query = query.filter_by(repair_record_id=int(repair_record_id))
            if metric:
                query = query.filter_by(metric=str(metric).lower())
            rows = query.order_by(InstrumentMeasurement.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]
