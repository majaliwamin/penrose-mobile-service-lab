"""Phase 10 QA, case-intelligence, compliance and analytics tests.

All records are synthetic and all diagnostic/repair facades are mocked. No
physical Android device, ADB/Fastboot command or flashing operation is used.
"""

import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.api.server import build_server
from app.core.database import init_db, session_scope
from app.services.diagnostics.redaction import mask_identifier
from app.services.quality import QualityWorkspaceService
from app.services.quality.audit import QualityAuditService
from app.services.quality.case_intelligence import MIN_SIMILARITY, SUGGESTION_LABEL
from app.services.quality.redaction_service import export_privacy_note

ROOT = Path(__file__).resolve().parents[1]
SENSITIVE_RAW_VALUES = (
    "owner@example.com",
    "+1 555 010 1234",
    "123456789012345",
    "acct-998877",
    "Bearer abcdefghijklmnop",
)


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "phase10.sqlite3"
    init_db(path)
    return path


def _seed_case(db_path, reference, notes, *, serial="PHASE10SERIAL0001",
               finding_id="power.battery_warm", model="Model-X", category="power"):
    """Insert one synthetic Phase 8/9 case chain without executing any command."""
    from app.models.diagnostics import (
        DiagnosticFindingRecord,
        DiagnosticResult,
        DiagnosticSession,
        RepairRecord,
        TechnicianObservation,
    )
    from app.models.repair import (
        RepairConfirmation,
        RepairPlan,
        RepairPreflight,
        RepairStepExecution,
        RepairVerification,
    )

    with session_scope(db_path) as session:
        record = RepairRecord(
            reference=reference, device_identifier=serial,
            status="ready_for_qa", notes=notes,
        )
        session.add(record)
        session.flush()

        diagnostic = DiagnosticSession(
            device_serial_masked=mask_identifier(serial),
            connection_mode="adb", repair_record_id=record.id, status="completed",
            modules_json=json.dumps(["power"]),
            result_json=json.dumps({
                "device": {"fields": {
                    "manufacturer": {"value": "Acme"},
                    "model": {"value": model},
                    "codename": {"value": "cyan"},
                }},
            }),
        )
        session.add(diagnostic)
        session.flush()

        finding = DiagnosticFindingRecord(
            session_id=diagnostic.id, finding_id=finding_id,
            title="Battery temperature warning", category=category, severity="warning",
            payload_json=json.dumps({"summary": "battery warm"}),
        )
        result = DiagnosticResult(
            session_id=diagnostic.id, module="power", test_key="battery.temperature",
            title="Battery temperature warning", status="warning", severity="warning",
            evidence_json=json.dumps(["battery warm"]),
        )
        observation = TechnicianObservation(
            session_id=diagnostic.id, author="local-technician", kind="observation",
            text_redacted="battery warm reported after charge",
        )
        session.add_all((finding, result, observation))

        plan = RepairPlan(
            repair_record_id=record.id, diagnostic_session_id=diagnostic.id,
            actor="local-technician", status="completed",
            device_serial_masked=mask_identifier(serial),
            device_serial_digest=hashlib.sha256(serial.encode("utf-8")).hexdigest(),
            actions_json=json.dumps([{"operation_id": "diagnostic.read"}]),
            notes_redacted="synthetic diagnostic-only plan",
        )
        session.add(plan)
        session.flush()

        preflight = RepairPreflight(
            plan_id=plan.id, actor="local-technician", status="pass",
            checks_json=json.dumps([{"name": "synthetic_check", "status": "pass"}]),
            blockers_json=json.dumps([]), digest="synthetic-preflight-digest",
        )
        session.add(preflight)
        session.flush()

        confirmation = RepairConfirmation(
            plan_id=plan.id, preflight_id=preflight.id, actor="local-technician",
            status="active", text_redacted="CONFIRM synthetic diagnostic-only plan",
            warnings_acknowledged=True, assertions_json=json.dumps({}),
            digest="synthetic-confirmation-digest",
        )
        session.add(confirmation)
        session.flush()

        step = RepairStepExecution(
            plan_id=plan.id, confirmation_id=confirmation.id,
            operation_id="diagnostic.read", sequence=1, status="succeeded",
            actor="local-technician", command_json=json.dumps({}),
            result_json=json.dumps({"status": "succeeded"}),
        )
        verification = RepairVerification(
            plan_id=plan.id, repair_record_id=record.id,
            before_session_id=diagnostic.id, after_session_id=diagnostic.id,
            actor="local-technician", verdict="passed",
            summary_json=json.dumps({"status": "passed"}),
            evidence_json=json.dumps([]), limitations_json=json.dumps([]),
        )
        session.add_all((step, verification))
        session.flush()

        return {
            "repair_record_id": record.id,
            "diagnostic_session_id": diagnostic.id,
            "finding_id": finding.id,
            "plan_id": plan.id,
            "preflight_id": preflight.id,
            "confirmation_id": confirmation.id,
            "step_id": step.id,
            "verification_id": verification.id,
            "reference": reference,
            "masked_device": mask_identifier(serial),
        }


def _mocked_facades(seed):
    """Return diagnostic/repair facades with deterministic synthetic evidence."""
    diagnostic_session = {
        "id": seed["diagnostic_session_id"],
        "created_at": "2026-11-27T00:00:00+00:00",
        "status": "completed",
        "db_status": "completed",
        "findings": [{
            "finding_id": "power.battery_warm",
            "category": "power",
            "severity": "warning",
            "title": "Battery temperature warning",
        }],
        "observations": [{
            "kind": "observation",
            "text": "battery warm reported after charge",
        }],
    }
    plan_detail = {
        "plan": {"id": seed["plan_id"], "diagnostic_session_id": seed["diagnostic_session_id"]},
        "preflights": [{"id": seed["preflight_id"], "status": "pass"}],
        "confirmations": [{"id": seed["confirmation_id"], "status": "active"}],
        "steps": [{"id": seed["step_id"], "status": "succeeded"}],
        "rollbacks": [],
    }
    verification = {"id": seed["verification_id"], "verdict": "passed"}
    diagnostics = SimpleNamespace(get_session=lambda _session_id: diagnostic_session)
    repair = SimpleNamespace(
        plan_detail=lambda _plan_id: plan_detail,
        get_verification=lambda _verification_id: verification,
    )
    return diagnostics, repair


@pytest.fixture
def quality(db_path):
    seed = _seed_case(
        db_path,
        "QA-1001",
        "battery warm owner@example.com imei=123456789012345",
    )
    diagnostics, repair = _mocked_facades(seed)
    service = QualityWorkspaceService(
        db_path, diagnostics=diagnostics, repair=repair
    )
    return service, seed


def _all_audit_events(db_path):
    with session_scope(db_path) as session:
        from app.models.quality import QualityAuditEvent

        return [row.to_dict() for row in session.query(QualityAuditEvent).order_by(QualityAuditEvent.id).all()]


def _review_with_complete_checklist(service, review_id):
    current = service.get_review(review_id)
    if current and current["review"]["status"] == "pending_qa":
        service.start_review(review_id, actor="reviewer-1", role="qa_reviewer")
    detail = service.get_review(review_id)
    for item in detail["checklist"]:
        service.update_checklist_item(
            review_id, item["id"], status="pass",
            evidence_ref=f"diagnostic_session:{item['id']}",
            notes="Synthetic evidence reviewed.",
            actor="reviewer-1", role="qa_reviewer",
        )
    return service.get_review(review_id)


def test_capabilities_are_readonly_and_evidence_based(quality):
    service, _seed = quality
    capabilities = service.capabilities()

    assert capabilities["service"] == "quality"
    assert capabilities["version"] == "phase10"
    assert capabilities["device_modification"] == "disabled"
    assert "No device-modifying command is invoked by Phase 10." in capabilities["qa"]["rules"]
    assert capabilities["audit_chain"]["status"] in {"empty", "verified"}
    assert "privacy" in capabilities["privacy_note"].lower()
    assert capabilities["case_intelligence"]["label"] == SUGGESTION_LABEL
    assert capabilities["case_intelligence"]["rubric"]["minimum_score"] == MIN_SIMILARITY
    assert set(capabilities["compliance"]["formats"]) == {"html", "pdf", "json", "csv"}


def test_audit_chain_records_events_and_detects_tampering(db_path):
    audit = QualityAuditService(db_path)
    first = audit.record("quality.test.first", actor="tech-1", role="technician",
                         repair_record_id=1, outcome="recorded")
    second = audit.record("quality.test.second", actor="reviewer-1", role="qa_reviewer",
                          repair_record_id=1, evidence_ref="qa_review:1", outcome="approved")
    audit.annotate(first["id"], "Synthetic correction appended.", actor="lead-1",
                   role="qa_lead", repair_record_id=1)

    events = _all_audit_events(db_path)
    assert [event["action"] for event in events] == [
        "quality.test.first", "quality.test.second", "quality.audit_annotation",
    ]
    assert events[0]["digest"] == first["digest"]
    assert events[1]["prev_hash"] == first["digest"]
    assert events[2]["details"]["corrected_event_id"] == first["id"]
    assert audit.verify_chain()["status"] == "verified"

    with session_scope(db_path) as session:
        from app.models.quality import QualityAuditEvent

        session.get(QualityAuditEvent, second["id"]).outcome = "tampered"
    result = audit.verify_chain()
    assert result["status"] == "failed"
    assert result["broken_event_id"] == second["id"]
    assert result["verified_count"] == 0


def test_qa_queue_requires_stored_verification_or_ready_state(quality, db_path, isolated_data_dir):
    service, seed = quality
    empty_service = QualityWorkspaceService(isolated_data_dir / "empty-qa.sqlite3")
    empty = empty_service.qa_queue()
    assert empty["status"] == "no_eligible_cases"
    assert empty["count"] == 0

    queue = service.qa_queue()
    assert queue["status"] == "ok"
    assert queue["count"] == 1
    case = queue["cases"][0]
    assert case["repair_record_id"] == seed["repair_record_id"]
    assert case["verification_verdict"] == "passed"
    assert case["device"].startswith("***")
    assert f"(id:{hashlib.sha256(b'PHASE10SERIAL0001').hexdigest()[:8]})" in case["device"]

    review = service.create_review(
        repair_record_id=seed["repair_record_id"], plan_id=seed["plan_id"],
        verification_id=seed["verification_id"], actor="tech-1", role="technician",
        notes="Review owner@example.com",
    )
    assert review["status"] == "pending_qa"
    assert review["checklist_template"] == "general"
    assert "owner@example.com" not in json.dumps(review)
    assert any(event["action"] == "qa.review_created" for event in _all_audit_events(db_path))


def test_qa_checklist_gates_signoff_and_transitions(quality, db_path):
    service, seed = quality
    review = service.create_review(
        repair_record_id=seed["repair_record_id"], plan_id=seed["plan_id"],
        verification_id=seed["verification_id"], actor="tech-1", role="technician",
    )
    service.start_review(review["id"], actor="reviewer-1", role="qa_reviewer")

    with pytest.raises(ValueError, match="checklist evidence is incomplete"):
        service.signoff(review["id"], decision="qa_passed", role="qa_reviewer")
    first_item = service.get_review(review["id"])["checklist"][0]
    with pytest.raises(ValueError, match="requires an evidence reference"):
        service.update_checklist_item(
            review["id"], first_item["id"], status="pass", role="qa_reviewer"
        )

    completed = _review_with_complete_checklist(service, review["id"])
    assert completed["checklist_status"]["status"] == "ready"
    assert completed["checklist_status"]["score_percent"] == 100.0
    evidence = completed["evidence"]
    assert evidence["plan"]["id"] == seed["plan_id"]
    assert evidence["verification"]["verdict"] == "passed"
    assert evidence["diagnostic_session"]["findings"][0]["category"] == "power"

    signed = service.signoff(
        review["id"], decision="qa_passed", justification="All synthetic evidence checked.",
        evidence_ref="diagnostic_session:1", actor="reviewer-1", role="qa_reviewer",
    )
    assert signed["review"]["status"] == "qa_passed"
    assert len(signed["signoff"]["digest"]) == 64
    assert service.completeness(seed["repair_record_id"])["overall"] == "complete"
    actions = [event["action"] for event in _all_audit_events(db_path)]
    assert "qa.item_updated" in actions
    assert "qa.signoff_recorded" in actions


def test_failed_signoff_defect_reopen_and_resolve_are_audited(quality, db_path):
    service, seed = quality
    review = service.create_review(repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician")
    _review_with_complete_checklist(service, review["id"])

    with pytest.raises(ValueError, match="requires reason, severity and corrective_action"):
        service.signoff(review["id"], decision="qa_failed", role="qa_reviewer")
    failed = service.signoff(
        review["id"], decision="qa_failed", justification="Verification mismatch.",
        evidence_ref="verification:1", role="qa_reviewer",
        defect={"reason": "Synthetic failure owner@example.com", "severity": "high",
                "corrective_action": "Review synthetic case."},
    )
    assert failed["review"]["status"] == "qa_failed"
    defects = service.list_defects(repair_record_id=seed["repair_record_id"])
    assert len(defects) == 1
    assert defects[0]["status"] == "open"
    assert "owner@example.com" not in json.dumps(defects)

    reopened = service.reopen(
        review["id"], reason="Reopen after review.", severity="medium",
        corrective_action="Repeat synthetic verification.", role="qa_reviewer",
    )
    assert reopened["review"]["status"] == "reopened"
    resolved = service.resolve_defect(defects[0]["id"], role="qa_reviewer", note="Resolved synthetically.")
    assert resolved["status"] == "resolved"

    actions = [event["action"] for event in _all_audit_events(db_path)]
    assert {"qa.defect_created", "qa.reopened", "qa.defect_resolved"} <= set(actions)


def test_overrides_require_qa_lead_and_justification(quality):
    service, seed = quality
    review = service.create_review(repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician")

    with pytest.raises(PermissionError, match="not permitted to override"):
        service.override(review["id"], new_status="qa_passed", justification="Nope",
                         role="qa_reviewer")
    with pytest.raises(ValueError, match="justification is required"):
        service.override(review["id"], new_status="qa_passed", justification="   ",
                         role="qa_lead")
    overridden = service.override(
        review["id"], new_status="qa_passed",
        justification="Documented synthetic exception token=Bearer abcdefghijklmnop.",
        evidence_ref="review:1", actor="lead-1", role="qa_lead",
    )
    assert overridden["review"]["status"] == "qa_passed"
    assert overridden["override"]["previous_status"] == "pending_qa"
    assert "[SECRET_REDACTED]" in overridden["override"]["justification"]
    assert "Bearer abcdefghijklmnop" not in json.dumps(overridden)


def test_case_index_search_similarity_and_feedback_are_labelled(quality, db_path):
    service, seed = quality
    second_seed = _seed_case(
        db_path, "QA-1002", "battery warm after charge",
        serial="PHASE10SERIAL0002", finding_id="power.battery_warm",
    )
    diagnostics, repair = _mocked_facades(seed)
    service.cases.diagnostics = diagnostics
    service.cases.repair = repair

    first = service.index_case(seed["repair_record_id"], actor="tech-1", role="technician")
    second = service.index_case(second_seed["repair_record_id"], actor="tech-1", role="technician")
    assert first["digest"] != second["digest"]
    assert "owner@example.com" not in json.dumps(first)

    found = service.search_cases(finding="battery", category="power")
    assert found["status"] == "ok"
    assert found["scope"]["total_matches"] == 2
    assert all(case["reference"].startswith("QA-") for case in found["cases"])

    similar = service.similar_cases(first["id"])
    assert similar["status"] == "ok"
    assert similar["scope"]["threshold"] == MIN_SIMILARITY
    assert similar["suggestions"][0]["id"] == second["id"]
    assert similar["label"] == SUGGESTION_LABEL
    assert similar["suggestions"][0]["match_reasons"]
    assert "diagnosis" in similar["suggestions"][0]["label"].lower()

    with pytest.raises(PermissionError, match="cannot index or provide case feedback"):
        service.record_feedback(second["id"], source_case_id=first["id"],
                                rating="helpful", role="compliance")
    feedback = service.record_feedback(
        second["id"], source_case_id=first["id"], rating="helpful",
        note="Synthetic match reviewer@example.com", actor="tech-1", role="technician",
    )
    assert feedback["rating"] == "helpful"
    assert "reviewer@example.com" not in json.dumps(feedback)
    assert any(event["action"] == "case.feedback_recorded" for event in _all_audit_events(db_path))


def test_case_similarity_suppressed_without_evidence(db_path):
    from app.models.diagnostics import RepairRecord
    from app.models.quality import CaseIndex

    with session_scope(db_path) as session:
        record = RepairRecord(reference="EMPTY-1", status="open")
        session.add(record)
        session.flush()
        session.add(CaseIndex(
            repair_record_id=record.id, reference=record.reference,
            digest="empty-synthetic-digest", category="unspecified",
            symptom_tokens_json=json.dumps([]), finding_tokens_json=json.dumps([]),
            action_tokens_json=json.dumps([]),
        ))

    service = QualityWorkspaceService(db_path)
    result = service.similar_cases(1)
    assert result["status"] == "insufficient_evidence"
    assert result["suggestions"] == []
    assert result["message"]


def test_redaction_applies_to_qa_notes_defects_and_case_previews(quality):
    service, seed = quality
    review = service.create_review(
        repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician",
        notes="Contact owner@example.com or +1 555 010 1234 subscriber_id=acct-998877",
    )
    service.create_defect(
        review["id"], reason="Found token=secret abcdefghijklmnop for user@example.com",
        severity="high", corrective_action="Redact before display.", role="qa_reviewer",
    )
    service.index_case(seed["repair_record_id"], actor="tech-1", role="technician")
    detail = service.get_review(review["id"])
    case = service.get_case(1)

    combined = json.dumps({"review": detail, "case": case}, ensure_ascii=False)
    for raw in SENSITIVE_RAW_VALUES:
        assert raw not in combined
    assert "[EMAIL_REDACTED]" in combined
    assert "[PHONE_REDACTED]" in combined
    assert "[ACCOUNT_REDACTED]" in combined


def test_completeness_reports_missing_or_insufficient_without_inference(quality, db_path):
    service, seed = quality
    complete = service.completeness(seed["repair_record_id"])
    assert complete["overall"] == "incomplete"
    assert "qa_signoff" in complete["missing"]
    assert service.completeness(9999) is None

    with session_scope(db_path) as session:
        from app.models.diagnostics import RepairRecord

        session.add(RepairRecord(reference="EMPTY-COMPLIANCE", status="open"))
    empty = service.completeness(2)
    assert empty["status"] == "insufficient_data"
    assert empty["overall"] == "insufficient_data"
    assert "no compliance status was inferred" in empty["message"]

    review = service.create_review(repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician")
    _review_with_complete_checklist(service, review["id"])
    service.signoff(review["id"], decision="qa_passed", justification="Synthetic pass.",
                    evidence_ref="verification:1", role="qa_reviewer")
    assert service.completeness(seed["repair_record_id"])["overall"] == "complete"


def test_compliance_export_is_permissioned_redacted_and_integrity_bound(quality, tmp_path):
    service, seed = quality
    review = service.create_review(
        repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician",
        notes="Contact owner@example.com imei=123456789012345",
    )
    _review_with_complete_checklist(service, review["id"])
    service.signoff(review["id"], decision="qa_passed", justification="Synthetic pass.",
                    evidence_ref="verification:1", role="qa_reviewer")
    service.index_case(seed["repair_record_id"], actor="tech-1", role="technician")

    with pytest.raises(PermissionError, match="requires compliance or qa_lead"):
        service.export_package(scope_type="case", scope_value=seed["repair_record_id"],
                               formats=["json"], role="technician",
                               redaction_acknowledged=True)
    with pytest.raises(ValueError, match="redaction_acknowledged"):
        service.export_package(scope_type="case", scope_value=seed["repair_record_id"],
                               formats=["json"], role="compliance")
    with pytest.raises(ValueError, match="formats must be a non-empty subset"):
        service.export_package(scope_type="case", scope_value=seed["repair_record_id"],
                               formats=["docx"], role="compliance",
                               redaction_acknowledged=True)

    exported = service.export_package(
        scope_type="case", scope_value=seed["repair_record_id"],
        formats=["html", "pdf", "json", "csv"], actor="auditor-1", role="compliance",
        redaction_acknowledged=True,
    )
    assert exported["status"] == "completed"
    assert set(exported["paths"]) == {"html", "pdf", "json", "csv"}
    assert re.fullmatch(r"[0-9a-f]{64}", exported["checksum_sha256"])
    assert exported["redaction_acknowledged"] is True
    assert export_privacy_note() in exported["privacy_note"]

    manifest = exported["manifest"]
    assert manifest["algorithm"] == "sha256"
    assert set(manifest["files"]) == {"html", "pdf", "json", "csv"}
    for fmt, info in manifest["files"].items():
        path = Path(exported["paths"][fmt])
        assert path.exists()
        assert path.stat().st_size == info["size_bytes"]
        content = path.read_bytes()
        assert re.fullmatch(r"[0-9a-f]{64}", info["sha256"])
        if fmt != "json":
            assert hashlib.sha256(content).hexdigest() == info["sha256"]
        for raw in SENSITIVE_RAW_VALUES:
            assert raw.encode("utf-8") not in content

    listed = service.list_exports()
    assert listed[0]["id"] == exported["id"]
    assert listed[0]["scope_type"] == "case"
    assert "privacy_note" in json.loads(Path(exported["paths"]["json"]).read_text(encoding="utf-8"))


def test_qa_report_writes_redacted_html_and_pdf(quality):
    service, seed = quality
    review = service.create_review(
        repair_record_id=seed["repair_record_id"], actor="tech-1", role="technician",
        notes="owner@example.com imei=123456789012345",
    )
    _review_with_complete_checklist(service, review["id"])
    service.signoff(review["id"], decision="qa_passed", justification="Synthetic pass.",
                    evidence_ref="verification:1", role="qa_reviewer")

    with pytest.raises(PermissionError):
        service.qa_report(review["id"], role="technician")
    html_report = service.qa_report(review["id"], report_format="html", role="qa_lead")
    pdf_report = service.qa_report(review["id"], report_format="pdf", role="qa_lead")
    for report in (html_report, pdf_report):
        path = Path(report["path"])
        assert path.exists() and path.stat().st_size > 0
        content = path.read_bytes()
        for raw in SENSITIVE_RAW_VALUES:
            assert raw.encode("utf-8") not in content


def test_analytics_reports_insufficient_data_and_accepts_masked_filters(quality, isolated_data_dir):
    service, seed = quality
    empty = QualityWorkspaceService(isolated_data_dir / "empty-analytics.sqlite3").metrics()
    assert empty["status"] == "insufficient_data"
    assert empty["scope"]["record_count"] == 0
    assert empty["qa_rates"]["status"] == "insufficient_data"
    assert empty["turnaround"]["status"] == "insufficient_data"

    metrics = service.metrics()
    assert metrics["status"] == "ok"
    assert metrics["scope"]["record_count"] == 1
    assert "power" in metrics["case_volume"]["by_category"]
    assert metrics["verification_outcomes"]["passed"] == 1
    assert all("PHASE10SERIAL0001" not in key for key in metrics["case_volume"]["by_device"])

    by_masked_device = service.metrics(device=seed["masked_device"])
    by_raw_device = service.metrics(device="PHASE10SERIAL0001")
    assert by_masked_device["scope"]["record_count"] == 1
    assert by_raw_device["scope"]["record_count"] == 1

    with pytest.raises(PermissionError):
        service.drilldown("case_volume", role="technician")
    drilldown = service.drilldown("case_volume", role="compliance")
    assert drilldown["status"] == "ok"
    assert drilldown["cases"][0]["repair_record_id"] == seed["repair_record_id"]


def test_phase10_migration_is_additive_after_phase9():
    migration = (ROOT / "alembic/versions/004_phase10_quality.py").read_text(encoding="utf-8")
    assert 'revision = "004_phase10"' in migration
    assert 'down_revision = "003_phase9"' in migration
    assert "Create only missing Phase 10 tables" in migration
    assert "for table in reversed(TABLES):" in migration
    assert "op.drop_column" not in migration
    assert "op.alter_column" not in migration
    assert "op.execute" not in migration


def test_browser_workspace_controls_are_unique_and_safety_labelled():
    html = (ROOT / "app/api/static/index.html").read_text(encoding="utf-8")
    ids = re.findall(r'id="([^"]+)"', html)
    duplicates = sorted({item for item in ids if ids.count(item) > 1})
    assert duplicates == []
    assert 'data-goto="quality"' in html
    assert 'id="quality"' in html
    assert "/api/quality/compliance/export" in html
    assert "not a confirmed" in html.lower() or "not confirmed" in html.lower()
    assert "No device is modified" in html


class _MockQuality:
    """Mocked facade used to verify API routing without real workflow calls."""

    def capabilities(self):
        return {"service": "quality", "version": "mock"}

    def qa_queue(self, **kwargs):
        return {"status": "ok", "count": 1, "cases": [{"repair_record_id": 9}], "kwargs": kwargs}

    def get_case(self, case_id):
        return {"case": {"id": case_id}}

    def create_review(self, **kwargs):
        if kwargs.get("role") == "compliance":
            raise PermissionError("role 'compliance' is not permitted to review")
        return {"id": 7, "received": kwargs}

    def export_package(self, **kwargs):
        if not kwargs.get("redaction_acknowledged"):
            raise ValueError("redaction_acknowledged must be true before an export is generated")
        return {"id": 3, "status": "completed", "received": kwargs}


@pytest.fixture
def api(db_path):
    server = build_server("127.0.0.1", 0, db_path, quality=_MockQuality())
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


def request(base, path, payload=None):
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method="POST" if data is not None else "GET",
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


def test_api_quality_routes_use_mocked_facade_and_map_errors(api):
    status, payload = request(api, "/")
    assert status == 200
    quality_routes = [item for item in payload["endpoints"] if "/api/quality/" in item]
    assert len(quality_routes) >= 26
    assert payload["version"] == "0.11.0-rc1"

    status, payload = request(api, "/api/quality/capabilities")
    assert (status, payload) == (200, {"service": "quality", "version": "mock"})

    status, payload = request(api, "/api/quality/qa/queue?limit=5")
    assert status == 200
    assert payload["kwargs"]["limit"] == 5

    status, payload = request(api, "/api/quality/case/12")
    assert (status, payload) == (200, {"case": {"id": 12}})

    status, payload = request(api, "/api/quality/qa/review", {"repair_record_id": 9})
    assert status == 201
    assert payload["received"]["repair_record_id"] == 9

    status, payload = request(api, "/api/quality/qa/review", {
        "repair_record_id": 9, "role": "compliance",
    })
    assert status == 403
    assert "not permitted" in payload["error"]

    status, payload = request(api, "/api/quality/compliance/export", {
        "scope_type": "case", "scope_value": 9, "formats": ["json"],
    })
    assert status == 400
    assert "redaction_acknowledged" in payload["error"]

    status, payload = request(api, "/api/quality/compliance/export", {
        "scope_type": "case", "scope_value": 9, "formats": ["json"],
        "redaction_acknowledged": True, "role": "compliance",
    })
    assert status == 201
    assert payload["status"] == "completed"
