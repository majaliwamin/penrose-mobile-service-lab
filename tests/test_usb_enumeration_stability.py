from app.services.connectivity.usb_stability import summarize_usb_stability
from app.services.diagnostics.dead_phone_assessment import assess_dead_phone


def _scan(status, count=0):
    return {"scan_status": status, "detected_devices": [{} for _ in range(count)]}


def test_repeated_positive_scans_are_consistently_visible():
    result = summarize_usb_stability([_scan("completed", 1), _scan("completed", 2)])
    assert result["status"] == "consistently_visible"
    assert result["positive_scan_count"] == 2
    assert result["completed_scan_transitions"] == 0


def test_positive_then_empty_scan_is_intermittent_enumeration():
    result = summarize_usb_stability([
        _scan("completed", 1), _scan("completed"), _scan("completed", 1),
    ])
    assert result["status"] == "intermittent_enumeration"
    assert result["completed_scan_transitions"] == 2
    assert "does not identify" in result["interpretation"]


def test_failed_scan_is_unknown_not_an_empty_scan():
    result = summarize_usb_stability([
        _scan("completed", 1), _scan("error"), _scan("completed", 1),
    ])
    assert result["status"] == "consistently_visible"
    assert result["unknown_or_failed_scan_count"] == 1
    assert result["empty_scan_count"] == 0


def test_empty_completed_scans_do_not_prove_dead_phone():
    result = summarize_usb_stability([_scan("completed"), _scan("completed")])
    assert result["status"] == "no_supported_interface_observed"
    assert "does not prove" in result["interpretation"]


def test_one_completed_scan_is_insufficient_for_stability_claim():
    result = summarize_usb_stability([_scan("completed", 1), _scan("unavailable")])
    assert result["status"] == "insufficient_observations"
    assert result["completed_scan_count"] == 1


def test_dead_phone_assessment_includes_repeated_usb_evidence():
    result = assess_dead_phone({
        "reported_mode": "intermittent",
        "usb_discovery_history": [_scan("completed", 1), _scan("completed")],
    })
    assert result["usb_stability_evidence"]["status"] == "intermittent_enumeration"
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"
    assert result["usb_stability_evidence"]["trusted_as_server_verified"] is False


def test_usb_history_is_bounded_and_validated():
    import pytest

    with pytest.raises(ValueError, match="at most 30"):
        summarize_usb_stability([_scan("completed")] * 31)
    with pytest.raises(TypeError, match="must be a list"):
        summarize_usb_stability({})
