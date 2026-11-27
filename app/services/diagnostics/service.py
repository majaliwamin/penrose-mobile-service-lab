"""Facade orchestrating Phase 8 diagnostic collection, persistence and reporting."""

import hashlib
import json
import threading
from datetime import datetime

from app.core.audit import AuditService
from app.core.config import data_dir
from app.core.database import get_session, init_db, session_scope
from app.core.logging import get_logger
from app.models.diagnostics import (
    DiagnosticFindingRecord,
    DiagnosticResult,
    DiagnosticSession,
    DiagnosticSetting,
    RepairRecord,
    ReportArtifact,
    TechnicianObservation,
)

from .adapters import DeviceGateway
from .audio_diagnostics import collect_audio
from .battery_diagnostics import collect_battery
from .camera_diagnostics import collect_camera
from .config import DEFAULT_THRESHOLDS, DIAGNOSTIC_MODULES, DiagnosticThresholds
from .connectivity_diagnostics import collect_connectivity
from .cpu_performance_diagnostics import collect_cpu_performance
from .device_identification import collect_device
from .display_touch_diagnostics import collect_display_touch
from .fault_correlation import evaluate_rules
from .instruments import InstrumentManager
from .log_intelligence import analyse_logs
from .models import (
    DeviceProfile,
    DiagnosticSessionResult,
    Evidence,
    Finding,
    LogEvent,
    LogSummary,
    TestResult,
    unavailable,
    utc_now,
)
from .redaction import mask_identifier, redact_text
from .reporting import safe_filename, write_html_report, write_pdf_report
from .sensor_diagnostics import collect_sensors
from .storage_diagnostics import collect_storage
from .thermal_diagnostics import collect_thermal

_log = get_logger("diagnostics")


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _result_from_dict(data):
    """Rebuild a DiagnosticSessionResult from persisted JSON for reporting."""
    profile_data = data.get("device") or {}
    device = DeviceProfile(
        serial=profile_data.get("serial", ""),
        connection_mode=profile_data.get("connection_mode", "unknown"),
        fields={key: Evidence(**item) for key, item in (profile_data.get("fields") or {}).items()},
        capabilities=profile_data.get("capabilities") or {},
    )
    tests = []
    for item in data.get("tests") or []:
        tests.append(TestResult(
            key=item["key"], module=item["module"], title=item["title"],
            status=item["status"], severity=item["severity"],
            observed_evidence=[Evidence(**evidence) for evidence in item.get("observed_evidence") or []],
            instructions=item.get("instructions") or [],
            limitations=item.get("limitations") or [],
            recommended_inspection_steps=item.get("recommended_inspection_steps") or [],
            required_tools=item.get("required_tools") or [],
            physical_inspection_required=item.get("physical_inspection_required", "unknown"),
        ))
    findings = [Finding(**item) for item in (data.get("findings") or [])]
    log_data = data.get("log_summary")
    log_summary = None
    if log_data:
        events = [LogEvent(**item) for item in log_data.get("events") or []]
        log_data = dict(log_data)
        log_data["events"] = events
        log_summary = LogSummary(**log_data)
    return DiagnosticSessionResult(
        created_at=data.get("created_at") or utc_now(),
        device=device,
        modules=data.get("modules") or [],
        tests=tests,
        findings=findings,
        log_summary=log_summary,
        instrument_states=data.get("instrument_states") or [],
        collection_notes=data.get("collection_notes") or [],
        status=data.get("status", "completed"),
        cancellation_reason=data.get("cancellation_reason"),
    )


class DiagnosticsWorkspaceService:
    """Non-destructive diagnostic workspace shared by API, web and desktop UIs."""

    def __init__(self, db_path=None, gateway=None, instruments=None, rules=None):
        self.db_path = db_path
        init_db(db_path)
        self.gateway = gateway or DeviceGateway()
        self._instruments = instruments or InstrumentManager()
        self.rules = rules
        self.audit = AuditService(db_path)
        self._cancel_lock = threading.Lock()
        self._cancelled_tokens: set[str] = set()

    # ---------------------------------------------------------------- settings
    def _stored_settings(self):
        with get_session(self.db_path) as session:
            return {
                row.key: _loads(row.value_json)
                for row in session.query(DiagnosticSetting).all()
            }

    def thresholds(self):
        return DiagnosticThresholds.load(stored=self._stored_settings())

    def settings(self):
        stored = self._stored_settings()
        return {
            "thresholds": DiagnosticThresholds.from_mapping(stored).to_dict(),
            "stored": stored,
            "configurable_keys": DEFAULT_THRESHOLDS,
        }

    def update_settings(self, values):
        if not isinstance(values, dict):
            raise TypeError("settings must be a JSON object")
        cleaned = {}
        for key, raw in values.items():
            if key not in DEFAULT_THRESHOLDS:
                raise ValueError(f"unknown setting: {key}")
            try:
                cleaned[key] = type(DEFAULT_THRESHOLDS[key])(raw)
            except (TypeError, ValueError) as exc:
                raise ValueError(f"invalid value for {key}") from exc
        with session_scope(self.db_path) as session:
            for key, value in cleaned.items():
                row = session.get(DiagnosticSetting, key)
                if row is None:
                    row = DiagnosticSetting(key=key, value_json=_dumps(value))
                else:
                    row.value_json = _dumps(value)
                    row.updated_at = datetime.now().astimezone()
                session.add(row)
        self.audit.record("diagnostics.settings_updated", "diagnostic_setting", None, keys=sorted(cleaned))
        return self.settings()

    def list_modules(self):
        return DIAGNOSTIC_MODULES

    def cancel(self, token):
        """Request safe cancellation after the current read-only step."""
        token = str(token or "").strip()
        if not token:
            raise ValueError("cancel token is required")
        with self._cancel_lock:
            self._cancelled_tokens.add(token)
        return {"token": token, "cancellation_requested": True}

    def _token_cancelled(self, token):
        with self._cancel_lock:
            return token in self._cancelled_tokens

    # ----------------------------------------------------------------- devices
    def list_devices(self):
        devices, errors = self.gateway.enumerate()
        return {"devices": devices, "capabilities": self.gateway.capabilities(), "errors": errors}

    def instruments(self):
        return [item.to_dict() for item in self._instruments.discover()]

    def instrument_capabilities(self):
        return self._instruments.capabilities()

    # ------------------------------------------------------------------ repair
    def create_repair_record(self, reference, device_identifier=None, notes=None):
        reference = str(reference or "").strip()
        if not reference:
            raise ValueError("reference is required")
        with session_scope(self.db_path) as session:
            if session.query(RepairRecord).filter_by(reference=reference).first():
                raise ValueError("a repair record with this reference already exists")
            row = RepairRecord(
                reference=redact_text(reference),
                device_identifier=mask_identifier(device_identifier),
                notes=redact_text(notes) if notes else None,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self.audit.record("diagnostics.repair_record_created", "repair_record", result["id"], reference=result["reference"])
        return result

    def list_repair_records(self, limit=50):
        with get_session(self.db_path) as session:
            rows = session.query(RepairRecord).order_by(RepairRecord.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def link_session(self, session_id, repair_record_id):
        with session_scope(self.db_path) as session:
            row = session.get(DiagnosticSession, session_id)
            repair = session.get(RepairRecord, repair_record_id)
            if row is None:
                raise ValueError("diagnostic session was not found")
            if repair is None:
                raise ValueError("repair record was not found")
            row.repair_record_id = repair_record_id
        self.audit.record("diagnostics.session_linked", "diagnostic_session", session_id,
                          repair_record_id=repair_record_id)
        return self.get_session(session_id)

    # ------------------------------------------------------------------- suite
    @staticmethod
    def _unsupported_test(module, reason):
        return TestResult(
            key=f"{module}.unavailable",
            module=module,
            title=f"{DIAGNOSTIC_MODULES.get(module, module)} unavailable",
            status="unsupported",
            severity="info",
            observed_evidence=[unavailable(module, "diagnostic_session", reason)],
            limitations=[reason],
            physical_inspection_required="unknown",
        )

    def _module_tests(self, module, gateway, serial, mode, thresholds, observations, audio_consent,
                      consent_reference):
        if module == "battery":
            return collect_battery(gateway, serial, thresholds)
        if module == "storage":
            return collect_storage(gateway, serial, thresholds)
        if module == "cpu_performance":
            return collect_cpu_performance(gateway, serial, thresholds)
        if module == "thermal":
            return collect_thermal(gateway, serial, thresholds)
        if module == "connectivity":
            return collect_connectivity(gateway, serial)
        if module == "display_touch":
            return collect_display_touch(gateway, serial, observations)
        if module == "audio":
            return collect_audio(audio_consent, observations, consent_reference)
        if module == "camera":
            return collect_camera(gateway, serial, observations)
        if module == "sensors":
            return collect_sensors(gateway, serial, observations)
        return []

    def run_session(self, serial=None, modules=None, repair_record_id=None, observations=None,
                    audio_consent=False, audio_consent_reference=None, include_logs=True,
                    progress=None, cancel_check=None, cancel_token=None):
        """Run a non-destructive diagnostic suite and persist the results."""
        thresholds = self.thresholds()
        requested = [item for item in (modules or DIAGNOSTIC_MODULES) if item in DIAGNOSTIC_MODULES]
        selected = ["device_identification", *(item for item in requested if item != "device_identification")]

        def emit(stage, percent):
            if progress:
                try:
                    progress(stage, percent)
                except Exception as exc:  # noqa: BLE001 - progress callbacks must not break diagnostics
                    _log.warning("diagnostic progress callback failed: %s", exc)

        def cancelled():
            if cancel_token and self._token_cancelled(cancel_token):
                return True
            if not cancel_check:
                return False
            try:
                return bool(cancel_check())
            except Exception:  # noqa: BLE001 - cancellation checks must be safe
                return False

        emit("enumerating", 5)
        devices, errors = self.gateway.enumerate()
        target = None
        if serial:
            target = next((item for item in devices if item["serial"] == serial), None)
            if target is None:
                target = {"serial": serial, "mode": "fastboot" if str(serial).upper() in {
                    "BOOTLOADER", "FASTBOOT"
                } else "adb", "interface": "adb"}
        elif devices:
            target = devices[0]
        if target is None:
            errors.append("No Android device is connected.")
        serial_value = target["serial"] if target else ""
        mode = target["mode"] if target else "none"
        profile = collect_device(self.gateway, serial_value, mode, thresholds)
        result = DiagnosticSessionResult(
            created_at=utc_now(), device=profile, modules=selected,
            collection_notes=[*(errors or []), *(["Audio recording consent was not granted."] if not audio_consent else [])],
        )
        result.instrument_states = [item.to_dict() for item in self._instruments.discover()]
        emit("identification", 15)

        for index, module in enumerate(selected):
            if cancelled():
                result.status = "cancelled"
                result.cancellation_reason = "Cancelled by technician."
                break
            if module == "device_identification":
                emit(module, 15)
                continue
            emit(module, 15 + int(65 * index / max(1, len(selected))))
            if not target:
                result.tests.append(self._unsupported_test(module, "No Android device is connected."))
                continue
            if mode in {"fastboot", "bootloader"} and module not in {"display_touch", "audio", "camera", "sensors"}:
                result.tests.append(self._unsupported_test(module, "Only Fastboot mode is available for this device."))
                continue
            tests = self._module_tests(
                module, self.gateway, serial_value, mode, thresholds, observations or {},
                audio_consent, audio_consent_reference,
            )
            result.tests.extend(tests)

        if "log_intelligence" in selected and not cancelled() and target and mode not in {"fastboot", "bootloader"}:
            emit("log_intelligence", 82)
            logs = self.gateway.adb.shell(serial_value, ["logcat", "-d", "-t", str(thresholds.logcat_lines)])
            if logs.ok:
                result.log_summary = analyse_logs(logs.stdout.splitlines(), thresholds)
                result.tests.append(TestResult(
                    key="log_intelligence.analysis", module="log_intelligence",
                    title="Redacted log analysis", status="passed", severity="info",
                    observed_evidence=[Evidence(
                        name="analysed_log_lines", value=result.log_summary.redacted_line_count,
                        status="detected", source="logcat", confidence="high",
                    )],
                    limitations=[*result.log_summary.criteria.values()],
                    physical_inspection_required="no",
                ))
            else:
                reason = logs.stderr.strip() or "Logcat was unavailable."
                result.log_summary = analyse_logs([], thresholds)
                result.log_summary.criteria["unavailable_reason"] = reason
                result.collection_notes.append("Logs were not analysed: " + reason)
                result.tests.append(self._unsupported_test("log_intelligence", reason))
        elif "log_intelligence" in selected:
            result.tests.append(self._unsupported_test(
                "log_intelligence", "No ADB log access is available in the current device state."
            ))

        if result.status != "cancelled":
            emit("correlation", 92)
            result.findings = evaluate_rules(result, thresholds, self.rules)
        emit("persisting", 96)
        session_id = self._persist(result, repair_record_id)
        emit("complete", 100)
        if cancel_token:
            with self._cancel_lock:
                self._cancelled_tokens.discard(cancel_token)
        self.audit.record("diagnostics.session_created", "diagnostic_session", session_id,
                          status=result.status, modules=selected, masked_device=profile.serial)
        return self.get_session(session_id)

    def _persist(self, result, repair_record_id=None):
        with session_scope(self.db_path) as session:
            row = DiagnosticSession(
                created_at=datetime.fromisoformat(result.created_at),
                device_serial_masked=result.device.serial,
                connection_mode=result.device.connection_mode,
                repair_record_id=repair_record_id,
                status=result.status,
                cancellation_reason=result.cancellation_reason,
                modules_json=_dumps(result.modules),
                result_json=_dumps(result.to_dict()),
            )
            session.add(row)
            session.flush()
            session_id = row.id
            for test in result.tests:
                session.add(DiagnosticResult(
                    session_id=session_id, module=test.module, test_key=test.key,
                    title=test.title, status=test.status, severity=test.severity,
                    evidence_json=_dumps([item.to_dict() for item in test.observed_evidence]),
                    details_json=_dumps({
                        "instructions": test.instructions,
                        "limitations": test.limitations,
                        "recommended_inspection_steps": test.recommended_inspection_steps,
                        "required_tools": test.required_tools,
                        "physical_inspection_required": test.physical_inspection_required,
                    }),
                ))
            for finding in result.findings:
                payload = finding.to_dict()
                session.add(DiagnosticFindingRecord(
                    session_id=session_id, finding_id=finding.finding_id, title=finding.title,
                    category=finding.category, severity=finding.severity, payload_json=_dumps(payload),
                ))
        return session_id

    # ----------------------------------------------------------------- history
    def get_session(self, session_id):
        with get_session(self.db_path) as session:
            row = session.get(DiagnosticSession, session_id)
            if row is None:
                return None
            data = _loads(row.result_json) or {}
            data.update({
                "id": row.id,
                "created_at": row.created_at.isoformat() if row.created_at else None,
                "repair_record_id": row.repair_record_id,
                "db_status": row.status,
            })
            observations = (
                session.query(TechnicianObservation)
                .filter_by(session_id=session_id).order_by(TechnicianObservation.created_at).all()
            )
            reports = (
                session.query(ReportArtifact)
                .filter_by(session_id=session_id).order_by(ReportArtifact.created_at.desc()).all()
            )
            repair = session.get(RepairRecord, row.repair_record_id) if row.repair_record_id else None
            data["observations"] = [item.to_dict() for item in observations]
            data["report_artifacts"] = [item.to_dict() for item in reports]
            data["repair_record"] = repair.to_dict() if repair else None
            return data

    def list_sessions(self, device_serial_masked=None, repair_record_id=None, limit=50):
        with get_session(self.db_path) as session:
            query = session.query(DiagnosticSession)
            if device_serial_masked:
                query = query.filter(DiagnosticSession.device_serial_masked.contains(device_serial_masked))
            if repair_record_id:
                query = query.filter_by(repair_record_id=repair_record_id)
            rows = query.order_by(DiagnosticSession.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def add_observation(self, session_id, text, kind="observation", author="local-technician"):
        if kind not in {"observation", "recommendation"}:
            raise ValueError("kind must be observation or recommendation")
        text = redact_text(text or "").strip()[:4000]
        if not text:
            raise ValueError("text is required")
        with session_scope(self.db_path) as session:
            if session.get(DiagnosticSession, session_id) is None:
                raise ValueError("diagnostic session was not found")
            row = TechnicianObservation(
                session_id=session_id, author=redact_text(author or "local-technician")[:80],
                kind=kind, text_redacted=text,
                metadata_json=_dumps({"status": "manual", "source": "technician_input"}),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self.audit.record("diagnostics.observation_added", "diagnostic_session", session_id, kind=kind)
        return result

    def list_observations(self, session_id):
        with get_session(self.db_path) as session:
            rows = (
                session.query(TechnicianObservation)
                .filter_by(session_id=session_id).order_by(TechnicianObservation.created_at).all()
            )
            return [row.to_dict() for row in rows]

    # ------------------------------------------------------------------ report
    def export_report(self, session_id, report_format="html", repair_record_id=None):
        report_format = str(report_format).lower()
        if report_format not in {"html", "pdf"}:
            raise ValueError("report format must be html or pdf")
        data = self.get_session(session_id)
        if data is None:
            raise ValueError("diagnostic session was not found")
        if repair_record_id is not None:
            data = self.link_session(session_id, repair_record_id)
        result = _result_from_dict(data)
        target_dir = data_dir() / "diagnostic_reports"
        target_dir.mkdir(parents=True, exist_ok=True)
        filename = safe_filename(f"diagnostic-{session_id}-{result.created_at}") + "." + report_format
        path = target_dir / filename
        writer = write_html_report if report_format == "html" else write_pdf_report
        writer(result, path, session_id=session_id, repair_record=data.get("repair_record"),
               observations=data.get("observations") or [])
        checksum = hashlib.sha256(path.read_bytes()).hexdigest()
        with session_scope(self.db_path) as session:
            row = ReportArtifact(
                session_id=session_id,
                repair_record_id=data.get("repair_record_id"),
                format=report_format,
                path=str(path.resolve()),
                checksum_sha256=checksum,
                metadata_json=_dumps({"size_bytes": path.stat().st_size, "filename": filename}),
            )
            session.add(row)
            session.flush()
            artifact = row.to_dict()
        self.audit.record("diagnostics.report_exported", "diagnostic_session", session_id,
                          format=report_format, path=artifact["path"])
        return artifact

    def list_reports(self, session_id=None, limit=50):
        with get_session(self.db_path) as session:
            query = session.query(ReportArtifact)
            if session_id:
                query = query.filter_by(session_id=session_id)
            rows = query.order_by(ReportArtifact.created_at.desc()).limit(limit).all()
            return [row.to_dict() for row in rows]

    def get_report(self, artifact_id):
        with get_session(self.db_path) as session:
            row = session.get(ReportArtifact, artifact_id)
            return row.to_dict() if row else None


__all__ = ["DiagnosticsWorkspaceService"]
