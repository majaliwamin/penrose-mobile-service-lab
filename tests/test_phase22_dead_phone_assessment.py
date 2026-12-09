import pytest

from app.services.diagnostics.dead_phone_assessment import assess_dead_phone


def test_dead_phone_with_damaged_port_does_not_claim_dead_board():
    result = assess_dead_phone({"reported_mode": "charging_port_damaged"})
    assert result["state"] == "awaiting_qualified_measurements"
    assert result["usb_path_available"] is None
    assert result["usb_path_status"] == "not_independently_verified"
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"
    assert "mainboard is dead" not in result["diagnostic_conclusion"]["summary"].lower()


def test_no_usb_and_no_measurements_requests_board_level_evidence():
    result = assess_dead_phone({"reported_mode": "usb_not_detected"})
    assert result["state"] == "awaiting_qualified_measurements"
    assert result["measurements"] == []
    assert any("board-side power assessment" in step for step in result["recommended_next_steps"])


def test_measurement_requires_real_source_and_reference():
    with pytest.raises(ValueError, match="source must be"):
        assess_dead_phone({
            "reported_mode": "no_response",
            "measurements": [{
                "metric": "battery_voltage", "value": 3.8, "unit": "V",
                "source": "estimated", "evidence_reference": "bench-note-1",
            }],
        })


def test_units_are_metric_specific():
    with pytest.raises(ValueError, match="must use unit"):
        assess_dead_phone({
            "reported_mode": "no_response",
            "measurements": [{
                "metric": "battery_voltage", "value": 3.8, "unit": "mV",
                "source": "instrument", "evidence_reference": "meter-reading-1",
            }],
        })


def test_bench_supply_requires_all_safety_gates_and_measurement():
    payload = {
        "reported_mode": "charging_port_disconnected",
        "bench_supply_used": True,
        "qualified_technician_confirmed": True,
        "manufacturer_procedure_confirmed": True,
        "polarity_verified": True,
        "current_limit_verified": False,
        "measurements": [{
            "metric": "bench_supply_current", "value": 0.0, "unit": "A",
            "source": "instrument", "evidence_reference": "meter-serial-redacted:reading-1",
        }],
    }
    with pytest.raises(ValueError, match="current-limit"):
        assess_dead_phone(payload)


def test_valid_bench_measurement_is_recorded_not_overinterpreted():
    result = assess_dead_phone({
        "reported_mode": "charging_port_disconnected",
        "bench_supply_used": True,
        "qualified_technician_confirmed": True,
        "manufacturer_procedure_confirmed": True,
        "polarity_verified": True,
        "current_limit_verified": True,
        "measurements": [{
            "metric": "bench_supply_current", "value": 0.12, "unit": "A",
            "source": "instrument", "evidence_reference": "instrument-id:reading-2",
        }],
    })
    assert result["state"] == "bench_evidence_recorded"
    assert result["measurements"][0]["value"] == 0.12
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"


def test_rejects_non_finite_or_negative_measurements():
    for value in (-0.1, float("nan"), float("inf")):
        with pytest.raises(ValueError):
            assess_dead_phone({
                "reported_mode": "no_response",
                "measurements": [{
                    "metric": "battery_voltage", "value": value, "unit": "V",
                    "source": "instrument", "evidence_reference": "reading-3",
                }],
            })
