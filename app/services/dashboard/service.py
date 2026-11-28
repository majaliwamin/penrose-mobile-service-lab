"""Live, read-only aggregation for the Penrose dashboard.

Every value returned here is derived from existing application records or from
actual local capability/device enumeration. No illustrative counts, fake
telemetry, fabricated device state or invented activity is produced.
"""

from __future__ import annotations

import json
import math
from collections import Counter
from datetime import UTC, datetime, timedelta

from app.core.audit import AuditService
from app.core.database import get_session, init_db
from app.models.audit import AuditEvent
from app.models.diagnostics import (
    DiagnosticFindingRecord,
    DiagnosticResult,
    DiagnosticSession,
    ReportArtifact,
)
from app.models.firmware import ArchiveStatus, SignatureStatus
from app.models.quality import QADefect
from app.models.security import SecurityAuditEvent
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.device_identification import collect_device
from app.services.diagnostics.redaction import mask_identifier
from app.services.firmware.workspace import FirmwareWorkspaceService
from app.services.security import SecurityWorkspaceService

VALID_PERIODS = (7, 30, 90, 0)
PLACEHOLDER_SERIALS = {"????????", "0123456789ABCDEF"}

HEALTH_WEIGHTS = {
    "ADB Service": 25,
    "Fastboot Mode": 15,
    "Device Connection": 25,
    "Device Stability": 20,
    "Local Service": 15,
}

_ACTIVITY_TITLES = {
    "firmware.import": "Firmware imported",
    "firmware.imported": "Firmware imported",
    "firmware.compatibility_check": "Compatibility check completed",
    "diagnostics.settings_updated": "Diagnostic thresholds updated",
    "diagnostics.repair_record_created": "Repair record created",
    "quality.compliance_export": "Compliance export generated",
    "auth.bootstrap": "Local administrator created",
    "auth.login": "Local sign-in",
    "auth.logout": "Local sign-out",
    "backup.created": "Backup created",
    "backup.restored": "Backup restored",
}


def _loads(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (TypeError, ValueError):
        return None


def _iso(value):
    return value.isoformat() if value else None


def _cutoff(days):
    if not days:
        return None
    return datetime.now(UTC) - timedelta(days=int(days))


def _in_period(iso_value, cutoff):
    if not iso_value:
        return False
    if cutoff is None:
        return True
    try:
        parsed = datetime.fromisoformat(str(iso_value))
    except ValueError:
        return False
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=UTC)
    return parsed >= cutoff


def _period(days):
    days = int(days) if days in VALID_PERIODS else 30
    return {
        "selected": days,
        "options": [
            {"label": "Last 7 Days", "days": 7},
            {"label": "Last 30 Days", "days": 30},
            {"label": "Last 90 Days", "days": 90},
            {"label": "All Time", "days": 0},
        ],
    }


def _severity_for(action):
    text = str(action or "").lower()
    if any(token in text for token in ("fail", "error", "denied", "blocked")):
        return "critical"
    if any(token in text for token in ("reset", "restore", "override", "disable")):
        return "warning"
    return "info"


def _category_for(action):
    text = str(action or "").lower()
    for prefix, category in (
        ("firmware", "firmware"),
        ("diagnostic", "diagnostics"),
        ("repair", "repair"),
        ("quality", "quality"),
        ("auth", "security"),
        ("backup", "backup"),
        ("settings", "settings"),
    ):
        if text.startswith(prefix):
            return category
    return "system"


class DashboardService:
    """Aggregate dashboard data without creating a parallel datastore."""

    def __init__(self, db_path=None, diagnostics=None, firmware=None, security=None,
                 connectivity=None):
        self.db_path = db_path
        init_db(self.db_path)
        self.diagnostics = diagnostics or DiagnosticsWorkspaceService(self.db_path)
        self.firmware = firmware or FirmwareWorkspaceService(self.db_path)
        self.security = security or SecurityWorkspaceService(self.db_path)
        self.audit = AuditService(self.db_path)
        self.connectivity = connectivity

    # ------------------------------------------------------------------ device
    def _enumeration(self):
        return self.diagnostics.list_devices()

    def _connectivity_evidence(self):
        """Count real connected endpoints reported by the Phase 13 service."""
        if not self.connectivity:
            return {"available": False, "count": 0, "transports": []}
        devices = self.connectivity.devices(None, include_target=False) or []
        connected_states = {"authorized", "connected", "paired"}
        connected = [
            item for item in devices
            if item.get("connection_state") in connected_states
            and str(item.get("transport") or "").startswith(("usb_", "wifi_"))
        ]
        return {
            "available": True,
            "count": len(connected),
            "transports": sorted({item.get("transport") for item in connected}),
        }

    def device_status(self, enumeration=None):
        """Return real connection state; never show stale or invented metrics."""
        enumeration = enumeration or self._enumeration()
        devices = [
            item for item in enumeration.get("devices", [])
            if item.get("serial") not in PLACEHOLDER_SERIALS
        ]
        if not devices:
            return {
                "status": "disconnected",
                "connected": False,
                "device": None,
                "fields": {},
                "metrics": {},
                "errors": enumeration.get("errors", []),
                "capabilities": enumeration.get("capabilities", {}),
                "instructions": (
                    "No device is visible to ADB or Fastboot. Use a data-capable cable, "
                    "File Transfer (MTP) mode, unlock the device and accept USB debugging; "
                    "then run Check USB detection in the Connectivity tab. No device "
                    "metrics are shown while disconnected."
                ),
            }

        target = devices[0]
        profile = collect_device(
            self.diagnostics.gateway,
            target["serial"],
            target.get("mode", "adb"),
            self.diagnostics.thresholds(),
        ).to_dict()
        fields = {}
        for name, item in (profile.get("fields") or {}).items():
            fields[name] = {
                "value": item.get("value"),
                "status": item.get("status"),
                "source": item.get("source"),
                "confidence": item.get("confidence"),
                "reason": item.get("reason"),
                "evidence_ref": item.get("evidence_ref"),
            }
        metrics = {
            "battery_level": fields.get("battery_level", {}).get("value"),
            "battery_status": fields.get("battery_status", {}).get("value"),
            "temperature_c": fields.get("temperature_c", {}).get("value"),
            "ram": fields.get("ram", {}).get("value"),
            "storage": fields.get("internal_storage", {}).get("value"),
        }
        if target.get("mode") in {"device", "adb"}:
            battery = self.diagnostics.gateway.adb.shell(
                target["serial"], ["dumpsys", "battery"]
            )
            if battery.ok:
                from app.engines.android_diagnostics.engine import parse_battery

                parsed = parse_battery(battery.stdout)
                raw_temperature = parsed.get("temperature")
                if raw_temperature not in (None, ""):
                    try:
                        metrics["temperature_c"] = round(float(raw_temperature) / 10.0, 1)
                    except (TypeError, ValueError):
                        metrics["temperature_c"] = None
        return {
            "status": "connected",
            "connected": True,
            "device": {
                "serial_masked": profile.get("serial") or mask_identifier(target["serial"]),
                "mode": profile.get("connection_mode"),
                "manufacturer": fields.get("manufacturer", {}).get("value"),
                "model": fields.get("model", {}).get("value"),
                "model_identifier": fields.get("codename", {}).get("value"),
                "android_version": fields.get("android_version", {}).get("value"),
                "build": fields.get("build_fingerprint", {}).get("value"),
                "security_patch": fields.get("security_patch_level", {}).get("value"),
                "chipset": fields.get("chipset_family", {}).get("value")
                or fields.get("soc", {}).get("value"),
                "ram": metrics["ram"],
                "storage": metrics["storage"],
            },
            "fields": fields,
            "metrics": metrics,
            "errors": enumeration.get("errors", []),
            "capabilities": enumeration.get("capabilities", {}),
            "collected_at": fields.get("collected_at", {}).get("value"),
            "instructions": None,
        }

    # -------------------------------------------------------------------- KPIs
    def kpis(self, enumeration=None, device_state=None):
        overview = self.firmware.overview()
        device_state = device_state or self.device_status(enumeration)
        firmware_rows = self.firmware.repository.list()
        month_cutoff = _cutoff(30)
        recent_firmware = sum(
            1 for row in firmware_rows
            if _in_period(row.get("imported_at"), month_cutoff)
        )
        total = int(overview.get("total") or 0)
        verified = int(overview.get("verified") or 0)
        firmware_issues = sum(
            1 for row in firmware_rows
            if row.get("archive_status") in {
                ArchiveStatus.INVALID.value, ArchiveStatus.INCOMPLETE.value,
            }
            or row.get("signature_status") == SignatureStatus.FAILED.value
        )
        with get_session(self.db_path) as session:
            diagnostic_results = session.query(DiagnosticResult).all()
            open_defects = session.query(QADefect).filter(
                QADefect.status == "open"
            ).count()
        diagnostic_issues = sum(
            1 for item in diagnostic_results
            if item.status in {"failed", "warning", "error"}
        )
        issues = firmware_issues + diagnostic_issues + int(open_defects)
        issue_denominator = len(diagnostic_results) + len(firmware_rows) + int(open_defects)
        recent_events = self.activity(limit=500)["items"]
        recent_count = sum(
            1 for item in recent_events
            if _in_period(item.get("timestamp"), _cutoff(1))
        )
        online = sum(
            1 for item in (enumeration or self._enumeration()).get("devices", [])
            if item.get("serial") not in PLACEHOLDER_SERIALS
            and item.get("mode") in {"device", "adb", "fastboot"}
        ) if enumeration else (1 if device_state.get("connected") else 0)
        return {
            "connected_devices": {
                "value": online,
                "subvalue": f"{online} online" if online else "No device connected",
                "context": "Live ADB/Fastboot enumeration; placeholder serials excluded.",
            },
            "firmware_packages": {
                "value": total,
                "subvalue": f"+{recent_firmware} in last 30 days",
                "context": "Repository rows; 30-day window uses imported_at.",
            },
            "verified_files": {
                "value": verified,
                "subvalue": (
                    f"{round(100.0 * verified / total, 1)}% of repository"
                    if total else "No repository records"
                ),
                "context": (
                    f"{verified} of {total} rows have signature_status=verified. "
                    "A calculated hash alone is not authenticity."
                ),
            },
            "issues_found": {
                "value": issues,
                "subvalue": (
                    f"{round(100.0 * issues / issue_denominator, 1)}% of checked records"
                    if issue_denominator else "No checked records"
                ),
                "context": (
                    "Counts failed/warning/error diagnostic results, invalid or "
                    "incomplete firmware archives, failed signatures and open QA defects."
                ),
            },
            "recent_activity": {
                "value": recent_count,
                "subvalue": datetime.now().astimezone().strftime("%d %b %Y"),
                "context": "Audit/security events and recorded sessions in the last 24 hours.",
            },
        }

    # --------------------------------------------------------------- analytics
    def firmware_analytics(self, days=30):
        rows = self.firmware.repository.list()
        cutoff = _cutoff(days)
        rows = [row for row in rows if _in_period(row.get("imported_at"), cutoff)]
        counts = Counter((row.get("manufacturer") or "Unknown") for row in rows)
        total = sum(counts.values())
        brands = [
            {
                "name": name,
                "count": count,
                "percent": round(100.0 * count / total, 1) if total else 0.0,
            }
            for name, count in counts.most_common()
        ]
        timeline_counter = Counter()
        for row in rows:
            timeline_counter[str(row.get("imported_at") or "")[:10]] += 1
        timeline = [
            {"date": day, "count": count}
            for day, count in sorted(timeline_counter.items())
        ]
        return {
            "status": "ok" if rows else "no_data",
            "period": _period(days),
            "total": total,
            "brands": brands,
            "timeline": timeline,
            "message": None if rows else "No firmware imports in the selected period.",
        }

    def firmware_table(self, *, search="", manufacturer="", android_version="",
                       page=1, page_size=5, sort_by="imported_at", descending=True):
        rows = self.firmware.repository.list(
            manufacturer=manufacturer or None,
            android_version=android_version or None,
            sort_by=sort_by,
            descending=descending,
        )
        if search:
            term = str(search).strip().lower()
            rows = [
                row for row in rows
                if term in " ".join(
                    str(row.get(key) or "") for key in (
                        "manufacturer", "exact_model", "codename", "chipset_model",
                        "build_number", "filename", "android_version",
                    )
                ).lower()
            ]
        total = len(rows)
        page = max(1, int(page or 1))
        page_size = max(1, min(50, int(page_size or 5)))
        pages = max(1, math.ceil(total / page_size))
        page = min(page, pages)
        start = (page - 1) * page_size
        visible = rows[start:start + page_size]
        table_rows = []
        for row in visible:
            status = row.get("archive_status") or "not_checked"
            if row.get("signature_status") == SignatureStatus.VERIFIED.value and status == ArchiveStatus.VALID.value:
                status = "verified"
            elif row.get("signature_status") == SignatureStatus.FAILED.value or status in {"invalid", "incomplete"}:
                status = "failed"
            table_rows.append({
                "id": row.get("id"),
                "brand": row.get("manufacturer") or "Unknown",
                "model": row.get("exact_model") or row.get("codename") or "—",
                "android": row.get("android_version") or "—",
                "build": row.get("build_number") or "—",
                "size": row.get("file_size") or 0,
                "date": str(row.get("imported_at") or "")[:10],
                "status": status,
            })
        return {
            "rows": table_rows,
            "total": total,
            "page": page,
            "page_size": page_size,
            "pages": pages,
            "showing": f"Showing {start + 1}-{min(start + page_size, total)} of {total} packages",
            "filters": {
                "search": search, "manufacturer": manufacturer,
                "android_version": android_version, "sort_by": sort_by,
                "descending": descending,
            },
        }

    # ---------------------------------------------------------------- activity
    def activity(self, limit=8):
        limit = max(1, min(200, int(limit or 8)))
        items = []
        with get_session(self.db_path) as session:
            for row in session.query(AuditEvent).order_by(
                AuditEvent.timestamp.desc()
            ).limit(limit * 2).all():
                action = row.action
                items.append({
                    "id": f"audit-{row.id}",
                    "timestamp": _iso(row.timestamp),
                    "category": _category_for(action),
                    "severity": _severity_for(action),
                    "title": _ACTIVITY_TITLES.get(action, action.replace(".", " ").title()),
                    "detail": row.entity_type or "application event",
                    "source": "application_audit",
                })
            for row in session.query(SecurityAuditEvent).order_by(
                SecurityAuditEvent.timestamp.desc()
            ).limit(limit * 2).all():
                action = row.action
                items.append({
                    "id": f"security-{row.id}",
                    "timestamp": _iso(row.timestamp),
                    "category": _category_for(action),
                    "severity": _severity_for(action) if row.outcome not in {"blocked", "failed"}
                    else "critical",
                    "title": _ACTIVITY_TITLES.get(action, action.replace(".", " ").title()),
                    "detail": f"{row.action} — {row.outcome}",
                    "source": "security_audit",
                })
            for row in session.query(DiagnosticSession).order_by(
                DiagnosticSession.created_at.desc()
            ).limit(limit).all():
                items.append({
                    "id": f"diagnostic-{row.id}",
                    "timestamp": _iso(row.created_at),
                    "category": "diagnostics",
                    "severity": "info" if row.status == "completed" else "warning",
                    "title": "Diagnostic session recorded",
                    "detail": f"Status: {row.status}; device: {row.device_serial_masked or 'not connected'}",
                    "source": "diagnostics",
                })
            for row in session.query(ReportArtifact).order_by(
                ReportArtifact.created_at.desc()
            ).limit(limit).all():
                items.append({
                    "id": f"report-{row.id}",
                    "timestamp": _iso(row.created_at),
                    "category": "reports",
                    "severity": "info",
                    "title": "Report exported",
                    "detail": f"Format: {str(row.format).upper()}",
                    "source": "reports",
                })
        items.sort(key=lambda item: item.get("timestamp") or "", reverse=True)
        return {
            "status": "ok" if items else "no_data",
            "items": items[:limit],
            "total_available": len(items),
            "view_all": "/api/audit",
            "message": None if items else "No recorded activity yet.",
        }

    # ------------------------------------------------------------------ health
    def health(self, enumeration=None, device_state=None):
        readiness = self.security.health()
        by_name = {item.get("name"): item for item in readiness.get("checks", [])}
        device_state = device_state or self.device_status(enumeration)

        def mapped(name, status, detail, weight):
            return {
                "name": name,
                "status": status,
                "detail": detail,
                "weight": weight,
            }

        adb = by_name.get("tool:adb", {})
        fastboot = by_name.get("tool:fastboot", {})
        with get_session(self.db_path) as session:
            recent_sessions = session.query(DiagnosticSession).order_by(
                DiagnosticSession.created_at.desc()
            ).limit(20).all()
        unstable = sum(
            1 for row in recent_sessions
            if row.status in {"failed", "error", "cancelled"}
        )
        if not recent_sessions:
            stability = mapped(
                "Device Stability", "unavailable",
                "No diagnostic sessions have been recorded.", HEALTH_WEIGHTS["Device Stability"],
            )
        elif unstable == 0:
            stability = mapped(
                "Device Stability", "healthy",
                f"{len(recent_sessions)} recent session(s) completed without failure.",
                HEALTH_WEIGHTS["Device Stability"],
            )
        elif unstable <= len(recent_sessions) / 4:
            stability = mapped(
                "Device Stability", "warning",
                f"{unstable} of {len(recent_sessions)} recent sessions failed or were cancelled.",
                HEALTH_WEIGHTS["Device Stability"],
            )
        else:
            stability = mapped(
                "Device Stability", "failed",
                f"{unstable} of {len(recent_sessions)} recent sessions failed or were cancelled.",
                HEALTH_WEIGHTS["Device Stability"],
            )
        readiness_status = readiness.get("status")
        connectivity = self._connectivity_evidence()
        if connectivity["count"]:
            device_check = mapped(
                "Device Connection", "healthy",
                f"{connectivity['count']} endpoint(s) observed by connectivity discovery "
                f"({', '.join(connectivity['transports'])}).",
                HEALTH_WEIGHTS["Device Connection"],
            )
        elif device_state.get("connected"):
            device_check = mapped(
                "Device Connection", "healthy",
                "Device enumerated by the diagnostics gateway over USB.",
                HEALTH_WEIGHTS["Device Connection"],
            )
        else:
            device_check = mapped(
                "Device Connection", "unavailable",
                "No device is connected over USB ADB/Fastboot or Wi-Fi ADB.",
                HEALTH_WEIGHTS["Device Connection"],
            )
        checks = [
            mapped(
                "ADB Service",
                "healthy" if adb.get("status") == "pass" else "not_configured",
                adb.get("detail") or "ADB availability was not checked.",
                HEALTH_WEIGHTS["ADB Service"],
            ),
            mapped(
                "Fastboot Mode",
                "healthy" if fastboot.get("status") == "pass" else "not_configured",
                fastboot.get("detail") or "Fastboot availability was not checked.",
                HEALTH_WEIGHTS["Fastboot Mode"],
            ),
            device_check,
            stability,
            mapped(
                "Local Service",
                "healthy" if readiness_status == "ready" else "failed",
                f"Deployment readiness: {readiness_status}.",
                HEALTH_WEIGHTS["Local Service"],
            ),
        ]
        applicable = [item for item in checks if item["status"] not in {"unavailable", "not_configured"}]
        total_weight = sum(item["weight"] for item in applicable)
        coverage = total_weight
        # Do not present a confident percentage from a single available check.
        if coverage < 60:
            score = None
            overall = "unavailable"
        else:
            score = round(
                sum(item["weight"] for item in applicable if item["status"] == "healthy")
                * 100 / total_weight, 1
            )
            if score >= 90 and all(item["status"] == "healthy" for item in applicable):
                overall = "healthy"
            elif score >= 70:
                overall = "warning"
            else:
                overall = "failed"
        return {
            "status": overall,
            "score": score,
            "coverage": coverage,
            "overall_label": {
                "healthy": "All systems operational",
                "warning": "Attention required",
                "failed": "Failed checks",
                "unavailable": "Insufficient checks to score",
            }[overall],
            "checks": checks,
            "formula": (
                "Weighted share of healthy checks among applicable checks. "
                "Unavailable and not-configured checks are excluded from the denominator. "
                "A score is shown only when at least 60 weight points are measurable. "
                "Weights: " + ", ".join(
                    f"{name}={weight}" for name, weight in HEALTH_WEIGHTS.items()
                ) + "."
            ),
            "checked_at": readiness.get("checked_at"),
        }

    # -------------------------------------------------------------- telemetry
    def performance(self, days=30):
        cutoff = _cutoff(days)
        series = {"cpu_usage": [], "memory_usage": [], "temperature": []}
        with get_session(self.db_path) as session:
            rows = session.query(DiagnosticResult, DiagnosticSession).join(
                DiagnosticSession, DiagnosticResult.session_id == DiagnosticSession.id
            ).all()
        wanted = {
            "cpu_utilisation_percent_since_boot": "cpu_usage",
            "memory_utilisation_percent": "memory_usage",
            "battery_temperature_c": "temperature",
        }
        for result, session_row in rows:
            if not _in_period(_iso(session_row.created_at), cutoff):
                continue
            evidence = _loads(result.evidence_json) or []
            timestamp = _iso(session_row.created_at)
            for item in evidence:
                key = wanted.get(item.get("name"))
                value = item.get("value")
                if not key or value is None or item.get("status") == "unavailable":
                    continue
                try:
                    number = float(value)
                except (TypeError, ValueError):
                    continue
                series[key].append({
                    "timestamp": timestamp,
                    "value": round(number, 1),
                    "evidence_ref": item.get("evidence_ref"),
                })
        populated = any(series.values())
        return {
            "status": "ok" if populated else "no_data",
            "period": _period(days),
            "series": series,
            "units": {
                "cpu_usage": "%", "memory_usage": "%", "temperature": "°C",
            },
            "message": (
                None if populated else
                "No recorded CPU, memory or temperature telemetry. Start a diagnostic "
                "session with a connected device to collect samples."
            ),
        }

    # ---------------------------------------------------------- diagnostics
    def diagnostic_summary(self, days=30):
        cutoff = _cutoff(days)
        with get_session(self.db_path) as session:
            rows = session.query(DiagnosticResult, DiagnosticSession).join(
                DiagnosticSession, DiagnosticResult.session_id == DiagnosticSession.id
            ).all()
            findings = session.query(DiagnosticFindingRecord, DiagnosticSession).join(
                DiagnosticSession, DiagnosticFindingRecord.session_id == DiagnosticSession.id
            ).all()
        counts = Counter()
        for result, session_row in rows:
            if _in_period(_iso(session_row.created_at), cutoff):
                counts[result.status] += 1
        recommendations = []
        for result, session_row in rows:
            if result.status not in {"warning", "failed", "error"}:
                continue
            if not _in_period(_iso(session_row.created_at), cutoff):
                continue
            detail = _loads(result.details_json) or {}
            steps = detail.get("recommended_inspection_steps") or []
            recommendations.append({
                "severity": result.severity,
                "title": result.title,
                "action": steps[0] if steps else "Review the recorded diagnostic evidence.",
                "evidence_ref": f"diagnostic_result:{result.id}",
            })
        for finding, session_row in findings:
            if finding.severity not in {"high", "critical"}:
                continue
            if not _in_period(_iso(session_row.created_at), cutoff):
                continue
            payload = _loads(finding.payload_json) or {}
            recommendations.append({
                "severity": finding.severity,
                "title": finding.title,
                "action": (
                    payload.get("recommended_action")
                    or "Review the finding with the technician before sign-off."
                ),
                "evidence_ref": f"diagnostic_finding:{finding.id}",
            })
        recommendations = recommendations[:5]
        return {
            "status": "ok" if rows else "no_data",
            "period": _period(days),
            "passed": counts.get("passed", 0),
            "warnings": counts.get("warning", 0),
            "failed": counts.get("failed", 0) + counts.get("error", 0),
            "recommendations": recommendations,
            "message": (
                None if rows else
                "No diagnostic results in the selected period; no summary is inferred."
            ),
        }

    # --------------------------------------------------------------- snapshot
    def snapshot(self, *, analytics_days=30, performance_days=30,
                 diagnostic_days=30, activity_limit=8, table_page=1,
                 table_size=5, table_sort="imported_at", table_order=True):
        enumeration = self._enumeration()
        device_state = self.device_status(enumeration)
        return {
            "generated_at": datetime.now(UTC).isoformat(),
            "safety": (
                "Read-only dashboard aggregation. No device modification, IMEI lookup "
                "or fabricated telemetry."
            ),
            "kpis": self.kpis(enumeration=enumeration, device_state=device_state),
            "device": device_state,
            "firmware_analytics": self.firmware_analytics(analytics_days),
            "activity": self.activity(activity_limit),
            "health": self.health(enumeration=enumeration, device_state=device_state),
            "firmware_table": self.firmware_table(
                page=table_page, page_size=table_size,
                sort_by=table_sort, descending=table_order,
            ),
            "performance": self.performance(performance_days),
            "diagnostic_summary": self.diagnostic_summary(diagnostic_days),
        }


__all__ = ["HEALTH_WEIGHTS", "VALID_PERIODS", "DashboardService"]
