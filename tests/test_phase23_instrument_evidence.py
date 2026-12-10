import pytest

from app.services.diagnostics.instrument_evidence import (
    compare_to_reference,
    validate_instrument_evidence,
)


def payload(**overrides):
    data = {
        "evidence_id": "case-1-reading-1",
        "metric": "voltage",
        "value": 3.82,
        "unit": "V",
        "source_type": "technician",
        "source_id": "bench-meter-serial-redacted",
        "source_protocol_status": "not_applicable",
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
    data.update(overrides)
    return data


def test_records_real_manual_observation_and_preserves_unknown_calibration():
    item = validate_instrument_evidence(payload())
    assert item.value == 3.82
    assert item.calibration_status == "unknown"
    assert item.physical_board_revision == "REV-verified-1"


@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_rejects_non_finite_readings(value):
    with pytest.raises(ValueError, match="finite"):
        validate_instrument_evidence(payload(value=value))


def test_instrument_reading_requires_validated_protocol():
    with pytest.raises(ValueError, match="validated read protocol"):
        validate_instrument_evidence(payload(source_type="instrument", source_protocol_status="unsupported"))


def test_validated_instrument_reading_is_accepted():
    item = validate_instrument_evidence(payload(
        source_type="instrument", source_protocol_status="validated",
        calibration_status="current", source_id="visa:USB0::INSTR",
    ))
    assert item.source_type == "instrument"


def test_timezone_is_mandatory():
    with pytest.raises(ValueError, match="timezone"):
        validate_instrument_evidence(payload(observed_at="2026-12-10T18:30:00"))


def test_reference_comparison_requires_exact_board_identity_and_conditions():
    item = validate_instrument_evidence(payload(
        physical_board_revision_status="independently_verified", pcb_verification_record_id=123
    )).to_dict()
    reference = {
        "reference_id": "ref-123",
        "source": "manufacturer service manual page 42",
        "manufacturer": "Samsung",
        "model": "SM-M135F",
        "physical_board_revision": "REV-verified-1",
        "physical_board_revision_status": "independently_verified",
        "metric": "voltage",
        "unit": "V",
        "value": 3.8,
        "conditions": {"power_state": "disconnected", "probe_mode": "DC"},
    }
    result = compare_to_reference(item, reference)
    assert result["status"] == "comparable"
    assert result["difference"] == pytest.approx(0.02)
    assert "no diagnostic threshold" in result["interpretation"]


def test_reference_for_another_board_revision_is_not_comparable():
    item = validate_instrument_evidence(payload(
        physical_board_revision_status="independently_verified", pcb_verification_record_id=123
    )).to_dict()
    reference = {
        "reference_id": "ref-123", "source": "document",
        "manufacturer": "Samsung", "model": "SM-M135F",
        "physical_board_revision": "REV-other",
        "physical_board_revision_status": "independently_verified", "metric": "voltage",
        "unit": "V", "value": 3.8,
        "conditions": {"power_state": "disconnected", "probe_mode": "DC"},
    }
    assert compare_to_reference(item, reference)["status"] == "not_comparable"


def test_missing_reference_and_conditions_stay_unavailable():
    item = validate_instrument_evidence(payload()).to_dict()
    assert compare_to_reference(item, None)["status"] == "unavailable"
    ref = {
        "reference_id": "ref", "source": "manual",
        "manufacturer": "Samsung", "model": "SM-M135F",
        "physical_board_revision": "REV-verified-1",
        "metric": "voltage", "unit": "V", "value": 3.8,
    }
    assert compare_to_reference(item, ref)["status"] == "insufficient_identity_verification"
