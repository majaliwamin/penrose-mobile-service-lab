import base64

import pytest

from app.core.database import session_scope
from app.models.diagnostics import DiagnosticSession, RepairRecord
from app.services.diagnostics.instrument_workspace import InstrumentWorkspaceService
from app.services.diagnostics.physical_pcb_verification import (
    PhysicalPCBVerificationService,
)


def evidence(source_id="meter:bench-01", source_type="technician",
             protocol="not_applicable", evidence_id="case-1-reading-1"):
    return {
        "evidence_id": evidence_id,
        "metric": "voltage",
        "value": 3.82,
        "unit": "V",
        "source_type": source_type,
        "source_id": source_id,
        "source_protocol_status": protocol,
        "observed_at": "2026-12-10T18:30:00+02:00",
        "operator": "technician-1",
        "evidence_reference": "case-1/photo-2",
        "manufacturer": "Samsung",
        "model": "SM-M135F",
        "physical_board_revision": "REV-verified-1",
        "physical_board_revision_status": "technician_reported",
        "calibration_status": "unknown",
        "conditions": {"power_state": "disconnected", "probe_mode": "DC"},
    }


def setup_case(db_path):
    service = InstrumentWorkspaceService(db_path)
    with session_scope(db_path) as session:
        repair = RepairRecord(reference="CASE-001")
        diagnostic = DiagnosticSession()
        session.add_all([repair, diagnostic])
        session.flush()
        return service, repair.id, diagnostic.id


def test_registry_and_measurements_persist_and_filter_by_case(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, session_id = setup_case(db_path)
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-01",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-100",
        "protocol_status": "unsupported",
        "calibration_status": "unknown",
    })
    assert instrument["status"] == "registered"
    assert instrument["protocol_status"] == "unsupported"

    recorded = service.record_measurement({
        "instrument_record_id": instrument["id"],
        "diagnostic_session_id": session_id,
        "repair_record_id": repair_id,
        "evidence": evidence(),
    })
    assert recorded["source_type"] == "technician"
    assert recorded["value"] == "3.82"
    assert len(service.list_measurements(repair_record_id=repair_id)) == 1
    assert len(service.list_measurements(diagnostic_session_id=session_id)) == 1
    assert service.list_measurements(instrument_record_id=instrument["id"])[0]["evidence_id"] == "case-1-reading-1"


def test_instrument_protocol_must_be_validated_in_registry_and_evidence(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, _ = setup_case(db_path)
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-02",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-200",
        "protocol_status": "unsupported",
    })
    with pytest.raises(ValueError, match="protocol must be validated"):
        service.record_measurement({
            "instrument_record_id": instrument["id"],
            "repair_record_id": repair_id,
            "evidence": evidence(source_id="meter:bench-02", source_type="instrument", protocol="validated"),
        })


def test_measurement_source_must_match_registered_instrument(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, _ = setup_case(db_path)
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-03",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-300",
    })
    with pytest.raises(ValueError, match="source_id must match"):
        service.record_measurement({
            "instrument_record_id": instrument["id"],
            "repair_record_id": repair_id,
            "evidence": evidence(source_id="meter:other"),
        })


def test_retired_instrument_cannot_record_new_measurements(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, _ = setup_case(db_path)
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-04",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-400",
    })
    service.retire_instrument(instrument["id"], reason="Out of service")
    with pytest.raises(ValueError, match="active instrument"):
        service.record_measurement({
            "instrument_record_id": instrument["id"],
            "repair_record_id": repair_id,
            "evidence": evidence(evidence_id="case-2-reading-1"),
        })


def test_duplicate_evidence_id_is_rejected(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, _ = setup_case(db_path)
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-05",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-500",
    })
    body = {
        "instrument_record_id": instrument["id"],
        "repair_record_id": repair_id,
        "evidence": evidence(source_id="meter:bench-05"),
    }
    service.record_measurement(body)
    with pytest.raises(ValueError, match="already been recorded"):
        service.record_measurement(body)


def test_registry_cannot_self_attest_validated_protocol(tmp_path):
    service = InstrumentWorkspaceService(str(tmp_path / "instruments.db"))
    with pytest.raises(ValueError, match="cannot be self-declared"):
        service.register_instrument({
            "instrument_id": "meter:unverified",
            "kind": "multimeter",
            "manufacturer": "Example Instruments",
            "model": "DMM-600",
            "protocol_status": "validated",
        })



def test_independent_revision_requires_matching_approved_pcb_record(tmp_path):
    db_path = str(tmp_path / "instruments.db")
    service, repair_id, _ = setup_case(db_path)
    pcb = PhysicalPCBVerificationService(db_path)
    pending = pcb.submit(
        {
            "device_ref": "a" * 32,
            "manufacturer": "Samsung",
            "model": "SM-M135F",
            "variant": "SM-M135F/DS",
            "board_revision": "REV-verified-1",
            "pcb_marking": "BOARD-MARKING-01",
            "source_url": "https://example.com/board-reference",
            "source_title": "Board reference",
            "image_base64": base64.b64encode(
                b"\x89PNG\r\n\x1a\n" + b"test-image-data"
            ).decode("ascii"),
        },
        actor="technician-a",
        detected_identity={
            "manufacturer": "Samsung",
            "model": "SM-M135F",
            "variant": "SM-M135F/DS",
        },
    )
    approved = pcb.approve(
        pending["id"],
        verifier="independent-reviewer",
        confirm=True,
        verification_reference="https://example.com/authoritative-board-document",
        verification_notes="Board marking and revision independently checked against the cited reference.",
    )
    instrument = service.register_instrument({
        "instrument_id": "meter:bench-01",
        "kind": "multimeter",
        "manufacturer": "Example Instruments",
        "model": "DMM-100",
    })
    observation = evidence()
    observation["physical_board_revision_status"] = "independently_verified"
    observation["pcb_verification_record_id"] = approved["id"]
    result = service.record_measurement({
        "instrument_record_id": instrument["id"],
        "repair_record_id": repair_id,
        "evidence": observation,
    })
    assert result["evidence"]["physical_board_revision_status"] == "independently_verified"
    assert result["evidence"]["pcb_verification_record_id"] == approved["id"]
