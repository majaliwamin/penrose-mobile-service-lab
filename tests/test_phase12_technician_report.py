"""Phase 12 consolidated technician report regression tests."""

from app.services.connectivity.technician_report import build_technician_report


def _device(state="authorized", freshness="fresh"):
    return {
        "device_id": "a" * 64,
        "display_name": "Galaxy M13",
        "transport": "usb_adb",
        "connection_state": state,
        "endpoint_masked": "PRIV…IAL",
        "freshness": {"status": freshness},
        "identification": {
            "manufacturer": "Samsung",
            "model": "SM-M135FU",
            "model_family": "Galaxy M13",
            "model_confidence": "high",
        },
        "provenance": "tool_observed",
        "confidence": "high",
    }


def test_report_combines_usb_diagnosis_oem_guidance_and_device_evidence():
    report = build_technician_report(
        generated_at="2026-12-09T15:00:00+00:00",
        devices=[_device("unauthorized")],
        usb_diagnosis={
            "diagnosis": {
                "code": "adb_authorization_required",
                "title": "Phone detected; ADB authorization is pending",
                "severity": "action",
                "cause": "ADB lists the phone but the phone has not authorized this computer.",
                "actions": ["Unlock the phone and approve the USB debugging authorization prompt."],
                "evidence": {"adb": "unauthorized", "windows_pnp": "detected"},
            },
            "manufacturer_guidance": {
                "manufacturer": "Samsung",
                "identified": True,
                "checks": ["Check Device Manager for the Samsung ADB interface."],
                "read_only": True,
            },
        },
        transport_reconciliation={"group_count": 1, "policy": "exact_identifier_only"},
        session_timeline={"persistent": True, "scope": "persistent_device_history", "event_count": 3},
    )

    assert report["summary"]["device_count"] == 1
    assert report["summary"]["finding_count"] >= 2
    assert report["manufacturer_guidance"]["manufacturer"] == "Samsung"
    assert report["history"]["event_count"] == 3
    assert report["safety"]["read_only"] is True
    assert all(item["safety"] == "manual_non_destructive" for item in report["recommendations"])


def test_report_never_contains_raw_serial_or_ip_and_marks_stale_as_not_disconnected():
    report = build_technician_report(
        generated_at="2026-12-09T15:00:00+00:00",
        devices=[_device("authorized", "stale")],
        session_timeline={"persistent": False, "scope": "current_application_session", "event_count": 1},
    )
    serialized = str(report)
    assert "PRIVATE-DEVICE-SERIAL" not in serialized
    assert "192.168.1.25" not in serialized
    stale = next(item for item in report["findings"] if item["code"] == "observation_stale")
    assert "not proof" in " ".join(stale["limitations"]).lower()


def test_report_deduplicates_manual_actions_and_keeps_candidates_unmerged():
    action = "Use the manufacturer's official support guidance before changing drivers."
    report = build_technician_report(
        generated_at="2026-12-09T15:00:00+00:00",
        devices=[],
        usb_diagnosis={
            "diagnosis": {
                "code": "usb_present_adb_missing",
                "title": "USB phone detected; ADB interface is missing",
                "severity": "warning",
                "cause": "Windows sees a likely phone but ADB does not.",
                "actions": [action],
                "evidence": {"adb": "no_devices"},
            },
            "manufacturer_guidance": {
                "manufacturer": "Samsung",
                "identified": True,
                "checks": [action],
            },
        },
        transport_reconciliation={
            "group_count": 2,
            "policy": "exact_identifier_only; model_metadata_candidates_are_not_merged",
        },
    )

    matching = [item for item in report["recommendations"] if item["step"] == action]
    assert len(matching) == 1
    assert report["transport_reconciliation"]["group_count"] == 2
    assert "not_merged" in report["transport_reconciliation"]["policy"]


def test_empty_evidence_report_does_not_invent_a_fault():
    report = build_technician_report(
        generated_at="2026-12-09T15:00:00+00:00",
        devices=[],
    )
    assert report["findings"][0]["code"] == "insufficient_evidence"
    assert report["findings"][0]["confidence"] == "low"
    assert report["findings"][0]["confirmed_hardware_fault"] is False
    assert report["safety"]["raw_identifiers_included"] is False


def test_service_report_uses_existing_evidence_without_running_device_commands():
    from app.services.connectivity.service import ConnectivityWorkspaceService

    class _ViewRBAC:
        @staticmethod
        def require(role, permission):
            assert permission == "diagnostics.view"

    service = object.__new__(ConnectivityWorkspaceService)
    service.rbac = _ViewRBAC()
    service.errors = []
    service.devices = lambda identity: [_device()]
    service.transport_reconciliation = lambda: {"group_count": 1, "policy": "exact_identifier_only"}
    service.session_timeline = lambda identity: {
        "persistent": True,
        "scope": "persistent_device_history",
        "event_count": 2,
    }
    service._record = lambda *args, **kwargs: None

    class _NoCommands:
        def __getattr__(self, name):
            raise AssertionError(f"report unexpectedly attempted device operation: {name}")

    service.usb = _NoCommands()
    result = service.technician_report(identity={"role": "administrator"})

    assert result["summary"]["device_count"] == 1
    assert result["history"]["event_count"] == 2


def test_report_derives_oem_guidance_from_identified_device_when_usb_report_absent():
    report = build_technician_report(
        generated_at="2026-12-09T15:00:00+00:00",
        devices=[_device()],
    )
    assert report["manufacturer_guidance"]["manufacturer"] == "Samsung"
    assert report["manufacturer_guidance"]["identified"] is True
    assert report["manufacturer_guidance"]["read_only"] is True
