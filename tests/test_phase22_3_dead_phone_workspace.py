"""Phase 22.3 dead-phone laboratory browser/API smoke tests."""

import json
import threading
import urllib.request

import pytest

from app.api.server import build_server


@pytest.fixture
def api(tmp_path, isolated_data_dir):
    server = build_server("127.0.0.1", 0, isolated_data_dir / "phase22-3.sqlite3")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def test_dead_phone_laboratory_page_is_served(api):
    request = urllib.request.Request(api + "/dead-phone", headers={"Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=5) as response:
        page = response.read().decode("utf-8")
        assert response.status == 200
        assert "Penrose · Dead Phone Laboratory" in page
        assert 'onclick="window.location.href' not in page
        assert "Run ADB / Fastboot / raw USB discovery" in page
        assert "/api/diagnostics/dead-phone-assessment" in page
        assert "sessionStorage" in page
        assert "Enable sound alerts" in page
        assert "Connection successful" in page
        assert "Diagnosis in progress" in page
        assert "Assessment completed" in page
        assert "Assessment request aborted" in page
        assert "aria-live=\"polite\"" in page


def test_dead_phone_assessment_api_returns_conservative_intake(api):
    payload = {"role": "administrator", "reported_mode": "no_response"}
    request = urllib.request.Request(
        api + "/api/diagnostics/dead-phone-assessment",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(request, timeout=5) as response:
        result = json.loads(response.read().decode("utf-8"))
    assert result["state"] == "awaiting_qualified_measurements"
    assert result["diagnostic_conclusion"]["status"] == "not_confirmed"
    assert result["measurements"] == []

 

def test_dead_phone_report_does_not_claim_usb_availability_from_symptom():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    result = assess_dead_phone({"reported_mode": "no_response"})
    assert result["usb_path_available"] is None
    assert result["usb_path_status"] == "not_independently_verified"


def test_dead_phone_measurements_reject_non_list_with_type_error():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    with pytest.raises(TypeError, match="measurements must be a list"):
        assess_dead_phone({"measurements": {}})


@pytest.mark.parametrize(
    "missing_gate",
    [
        "qualified_technician_confirmed",
        "manufacturer_procedure_confirmed",
        "polarity_verified",
        "current_limit_verified",
    ],
)
def test_dead_phone_bench_supply_requires_every_safety_gate(missing_gate):
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    payload = {
        "reported_mode": "no_response",
        "bench_supply_used": True,
        "qualified_technician_confirmed": True,
        "manufacturer_procedure_confirmed": True,
        "polarity_verified": True,
        "current_limit_verified": True,
        "measurements": [{
            "metric": "bench_supply_voltage",
            "value": 0.0,
            "unit": "V",
            "source": "instrument",
            "evidence_reference": "bench-log-001",
        }],
    }
    payload[missing_gate] = False
    with pytest.raises(ValueError, match="bench-supply evidence requires"):
        assess_dead_phone(payload)


def test_main_navigation_links_to_dead_phone_laboratory(api):
    request = urllib.request.Request(api + "/", headers={"Accept": "text/html"})
    with urllib.request.urlopen(request, timeout=5) as response:
        page = response.read().decode("utf-8")
        assert response.status == 200
        assert 'href="/dead-phone"' in page


def test_completed_usb_discovery_with_interface_is_recorded_as_positive_observation():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    result = assess_dead_phone({
        "reported_mode": "no_response",
        "usb_discovery": {
            "scan_status": "completed",
            "detected_devices": [{"channel": "raw_usb", "state": "EDL"}],
        },
    })
    assert result["usb_path_available"] is True
    assert result["usb_path_status"] == "supported_interface_detected"
    assert result["usb_discovery_evidence"]["trusted_as_server_verified"] is False


def test_empty_completed_usb_discovery_does_not_prove_usb_path_unavailable():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    result = assess_dead_phone({
        "reported_mode": "no_response",
        "usb_discovery": {"scan_status": "completed", "detected_devices": []},
    })
    assert result["usb_path_available"] is None
    assert result["usb_path_status"] == "no_supported_interface_detected_not_proof_of_unavailability"


def test_failed_usb_discovery_remains_unverified():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    result = assess_dead_phone({
        "reported_mode": "no_response",
        "usb_discovery": {"scan_status": "completed_with_errors", "detected_devices": []},
    })
    assert result["usb_path_available"] is None
    assert result["usb_path_status"] == "not_independently_verified"


def test_usb_discovery_rejects_invalid_device_collection():
    from app.services.diagnostics.dead_phone_assessment import assess_dead_phone

    with pytest.raises(TypeError, match="detected_devices must be a list"):
        assess_dead_phone({
            "reported_mode": "no_response",
            "usb_discovery": {"scan_status": "completed", "detected_devices": {}},
        })
