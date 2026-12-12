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



def test_board_level_measurement_requires_named_test_point():
    with pytest.raises(ValueError, match="requires a named test_point"):
        assess_dead_phone({
            "reported_mode": "no_response",
            "measurements": [{
                "metric": "diode_drop_voltage", "value": 0.42, "unit": "V",
                "source": "instrument", "evidence_reference": "meter:reading-rail-a",
            }],
        })


def test_board_level_measurement_records_test_point_instrument_and_conditions():
    result = assess_dead_phone({
        "reported_mode": "no_response",
        "measurements": [{
            "metric": "rail_resistance_to_ground", "value": 128.0, "unit": "ohm",
            "source": "instrument", "evidence_reference": "meter:reading-rail-a",
            "test_point": "PP_VDD_MAIN", "instrument_model": "DMM model X",
            "instrument_id": "asset-004", "test_conditions": "Battery disconnected; diode/ohms mode",
        }],
    })
    reading = result["measurements"][0]
    assert reading["test_point"] == "PP_VDD_MAIN"
    assert reading["instrument_model"] == "DMM model X"
    assert reading["instrument_id"] == "asset-004"
    assert reading["test_conditions"] == "Battery disconnected; diode/ohms mode"
    assert result["measurement_quality"]["with_named_test_point"] == 1
    assert result["measurement_quality"]["with_instrument_identity"] == 1
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"


def test_thermal_and_boot_current_evidence_are_recorded_without_threshold_claims():
    result = assess_dead_phone({
        "reported_mode": "no_response",
        "measurements": [
            {"metric": "thermal_temperature", "value": 31.4, "unit": "C",
             "source": "instrument", "evidence_reference": "ir:frame-1",
             "test_point": "U_PMIC", "instrument_model": "IR camera"},
            {"metric": "boot_current", "value": 0.08, "unit": "A",
             "source": "instrument", "evidence_reference": "psu:sample-1"},
        ],
    })
    assert [item["metric"] for item in result["measurements"]] == [
        "thermal_temperature", "boot_current"
    ]
    assert any("universal thresholds" in item for item in result["limitations"])
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"
