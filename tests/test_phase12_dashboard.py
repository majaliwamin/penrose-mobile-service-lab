from ui_utils import ui_source

"""Phase 12 dashboard aggregation, safety and integration tests.

Fixtures use synthetic SQLite records and stub device enumeration. No Android
device, ADB/Fastboot action, flashing or telemetry capture is required. The
tests verify that dashboard values come from application records and that empty
or unavailable states are reported rather than filled with screenshot values.
"""

import hashlib
import json
import re
import threading
import urllib.error
import urllib.request
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

import app.services.dashboard.service as dashboard_module
from app.api.server import build_server
from app.core.database import init_db, session_scope
from app.models.audit import AuditEvent
from app.models.diagnostics import (
    DiagnosticResult,
    DiagnosticSession,
    ReportArtifact,
)
from app.models.firmware import (
    ArchiveStatus,
    FirmwareFormat,
    FirmwarePackage,
    SignatureStatus,
    SourceClassification,
)
from app.services.dashboard import DashboardService
from app.services.firmware import FirmwareRepository
from app.services.firmware.schemas import (
    FirmwareMetadata,
    FormatIdentification,
    IntegrityResult,
)
from app.services.security import SecurityWorkspaceService

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "DashboardTestPass9!"


class FakeShellResult:
    ok = False
    stdout = ""


class FakeAdb:
    def shell(self, serial, command):
        return FakeShellResult()


class FakeGateway:
    adb = FakeAdb()


class FakeDiagnostics:
    def __init__(self, devices=None, errors=None):
        self.enumeration = {
            "devices": devices or [],
            "capabilities": {"adb": True, "fastboot": False},
            "errors": errors or [],
        }
        self.gateway = FakeGateway()

    def list_devices(self):
        return self.enumeration

    def thresholds(self):
        return {}


class FakeSecurity:
    def __init__(self, *, adb="pass", fastboot="pass", status="ready"):
        self.status = status
        self.checks = [
            {"name": "tool:adb", "status": adb, "detail": "stub adb state"},
            {"name": "tool:fastboot", "status": fastboot, "detail": "stub fastboot state"},
        ]

    def health(self):
        return {
            "status": self.status,
            "checked_at": datetime.now(UTC).isoformat(),
            "checks": self.checks,
        }


def fake_profile(monkeypatch, *, serial="A1B2C3D4", model="Pixel 8", battery="78%"):
    def collect(gateway, target_serial, mode="adb", thresholds=None):
        fields = {
            "manufacturer": {"value": "Google", "status": "detected", "source": "getprop"},
            "model": {"value": model, "status": "detected", "source": "getprop"},
            "codename": {"value": "husky", "status": "detected", "source": "getprop"},
            "android_version": {"value": "14", "status": "detected", "source": "getprop"},
            "build_fingerprint": {"value": "google/husky", "status": "detected", "source": "getprop"},
            "security_patch_level": {"value": "2026-11-05", "status": "detected", "source": "getprop"},
            "chipset_family": {"value": "Tensor", "status": "inferred", "source": "getprop"},
            "ram": {"value": "8 GiB", "status": "detected", "source": "meminfo"},
            "internal_storage": {"value": "128 GiB", "status": "detected", "source": "df"},
            "battery_level": {"value": battery, "status": "detected", "source": "dumpsys battery"},
        }

        class Profile:
            @staticmethod
            def to_dict():
                return {
                    "serial": serial,
                    "connection_mode": mode,
                    "fields": fields,
                    "capabilities": {},
                }

        return Profile()

    monkeypatch.setattr(dashboard_module, "collect_device", collect)


@pytest.fixture
def db_path(isolated_data_dir):
    path = isolated_data_dir / "dashboard.sqlite3"
    init_db(path)
    return path


def service(db_path, monkeypatch, *, devices=None, security=None):
    fake_profile(monkeypatch)
    diagnostics = FakeDiagnostics(devices)
    return DashboardService(
        db_path, diagnostics=diagnostics, security=security or FakeSecurity()
    )


def add_firmware(db_path, *, manufacturer="Samsung", model="SM-A14", version="13",
                 imported_at=None):
    repo = FirmwareRepository(db_path)
    path = db_path.parent / f"{model}-{version}.zip"
    path.write_bytes(b"firmware")
    metadata = FirmwareMetadata(
        manufacturer=manufacturer, exact_model=model, codename="a14",
        android_version=version, region="EU", chipset_model="exynos850",
    )
    digest = hashlib.sha256(f"{model}-{version}".encode()).hexdigest()
    result = IntegrityResult(
        sha256=digest,
        file_size=4096,
        archive_status=ArchiveStatus.VALID,
        hash_calculated=True,
    )
    result.contents = ["system.img"]
    result.partitions = ["system"]
    package = repo.add(
        path, metadata,
        FormatIdentification(format=FirmwareFormat.ZIP, confidence="high"), result,
        source_classification=SourceClassification.OEM,
    )
    with session_scope(db_path) as session:
        row = session.get(FirmwarePackage, package["id"])
        row.signature_status = SignatureStatus.VERIFIED.value
        if imported_at:
            row.imported_at = imported_at
        session.commit()
    return package["id"]


def add_diagnostics(db_path, *, count=1, status="passed", evidence=None, days=1):
    created = datetime.now(UTC) - timedelta(days=days)
    with session_scope(db_path) as session:
        session_row = DiagnosticSession(
            created_at=created, device_serial_masked="****C3D4",
            connection_mode="adb", status="completed",
        )
        session.add(session_row)
        session.flush()
        for index in range(count):
            session.add(DiagnosticResult(
                session_id=session_row.id, module="device_identification",
                test_key=f"test_{index}", title=f"Test {index}", status=status,
                severity="warning" if status == "warning" else "info",
                evidence_json=json.dumps(evidence or []),
                details_json=json.dumps({
                    "recommended_inspection_steps": ["Inspect the device"],
                }),
            ))
        session.add(ReportArtifact(
            session_id=session_row.id, format="json", path="reports/session.json",
        ))
        session.commit()
        return session_row.id


def request(base, path, payload=None, token=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path, data=data,
        method=method or ("POST" if data is not None else "GET"), headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def api(db_path):
    server = build_server("127.0.0.1", 0, db_path)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


# ---------------------------------------------------------------- empty state
def test_empty_snapshot_reports_unavailable_instead_of_invented_values(db_path, monkeypatch):
    snapshot = service(db_path, monkeypatch).snapshot()

    assert snapshot["kpis"]["connected_devices"]["value"] == 0
    assert snapshot["kpis"]["firmware_packages"]["value"] == 0
    assert snapshot["kpis"]["verified_files"]["value"] == 0
    assert snapshot["kpis"]["issues_found"]["value"] == 0
    assert snapshot["device"]["connected"] is False
    assert snapshot["device"]["device"] is None
    assert snapshot["device"]["metrics"] == {}
    assert "No device metrics" in snapshot["device"]["instructions"]
    assert snapshot["firmware_analytics"]["status"] == "no_data"
    assert snapshot["firmware_analytics"]["brands"] == []
    assert snapshot["performance"]["status"] == "no_data"
    assert snapshot["activity"]["status"] == "no_data"
    assert snapshot["firmware_table"]["rows"] == []
    assert snapshot["diagnostic_summary"]["recommendations"] == []

    health = snapshot["health"]
    assert health["score"] is None
    assert health["coverage"] < 60
    assert health["overall_label"] == "Insufficient checks to score"
    assert "at least 60 weight points" in health["formula"]
    statuses = {item["name"]: item["status"] for item in health["checks"]}
    assert statuses["Device Connection"] == "unavailable"
    assert statuses["Device Stability"] == "unavailable"


# ------------------------------------------------------------- populated data
def test_snapshot_aggregates_real_records_and_device_provenance(db_path, monkeypatch):
    add_firmware(db_path, manufacturer="Samsung", model="SM-A14", version="13")
    add_firmware(db_path, manufacturer="Xiaomi", model="Redmi", version="14")
    add_diagnostics(
        db_path, count=2, status="passed",
        evidence=[
            {
                "name": "cpu_utilisation_percent_since_boot", "value": 42.5,
                "status": "detected", "source": "dumpsys cpuinfo",
                "evidence_ref": "ev:cpu-1",
            },
            {
                "name": "memory_utilisation_percent", "value": 61.2,
                "status": "detected", "source": "dumpsys meminfo",
                "evidence_ref": "ev:mem-1",
            },
        ],
    )
    with session_scope(db_path) as session:
        session.add(AuditEvent(
            action="firmware.import", entity_type="firmware_package",
            entity_id="1", actor="local-user",
        ))
    security = SecurityWorkspaceService(db_path)
    security.audit.record(
        "auth.login", actor="admin", role="administrator",
        target_type="session", target_id="1", outcome="success",
    )

    dashboard = service(
        db_path, monkeypatch,
        devices=[{"serial": "A1B2C3D4", "mode": "device", "interface": "usb"}],
    )
    snapshot = dashboard.snapshot()

    assert snapshot["kpis"]["connected_devices"]["value"] == 1
    assert snapshot["kpis"]["firmware_packages"]["value"] == 2
    assert snapshot["kpis"]["verified_files"]["value"] == 2
    assert snapshot["device"]["connected"] is True
    assert snapshot["device"]["device"]["serial_masked"] == "A1B2C3D4"
    assert snapshot["device"]["device"]["model"] == "Pixel 8"
    assert snapshot["device"]["fields"]["model"]["source"] == "getprop"

    analytics = snapshot["firmware_analytics"]
    assert analytics["total"] == 2
    assert {item["name"] for item in analytics["brands"]} == {"Samsung", "Xiaomi"}
    assert sum(item["count"] for item in analytics["brands"]) == 2

    assert snapshot["health"]["coverage"] == 100
    assert snapshot["health"]["score"] is not None
    assert "ADB Service=25" in snapshot["health"]["formula"]

    performance = snapshot["performance"]
    assert performance["status"] == "ok"
    assert performance["series"]["cpu_usage"][0]["value"] == 42.5
    assert performance["series"]["memory_usage"][0]["evidence_ref"] == "ev:mem-1"
    assert performance["series"]["temperature"] == []

    assert snapshot["diagnostic_summary"]["passed"] == 2
    assert snapshot["activity"]["status"] == "ok"
    assert any(item["source"] == "application_audit" for item in snapshot["activity"]["items"])
    assert any(item["source"] == "security_audit" for item in snapshot["activity"]["items"])


def test_firmware_table_search_filter_sort_and_pagination(db_path, monkeypatch):
    for index in range(7):
        add_firmware(
            db_path, manufacturer="Samsung" if index % 2 else "Tecno",
            model=f"M{index}", version="13" if index % 3 else "14",
        )
    dashboard = service(db_path, monkeypatch)

    first = dashboard.firmware_table(page=1, page_size=3, sort_by="model", descending=False)
    assert first["total"] == 7 and len(first["rows"]) == 3
    assert first["pages"] == 3
    assert [row["model"] for row in first["rows"]] == ["M0", "M1", "M2"]
    assert first["showing"] == "Showing 1-3 of 7 packages"

    last = dashboard.firmware_table(page=3, page_size=3, sort_by="model", descending=False)
    assert [row["model"] for row in last["rows"]] == ["M6"]

    filtered = dashboard.firmware_table(manufacturer="Tecno", page_size=20)
    assert filtered["total"] == 4
    assert all(row["brand"] == "Tecno" for row in filtered["rows"])

    searched = dashboard.firmware_table(search="m4", page_size=20)
    assert searched["total"] == 1 and searched["rows"][0]["model"] == "M4"

    versions = dashboard.firmware_table(android_version="14", page_size=20)
    assert versions["total"] == 3


def test_health_score_omitted_when_too_few_measurable_checks(db_path, monkeypatch):
    dashboard = service(
        db_path, monkeypatch,
        devices=[{"serial": "A1B2C3D4", "mode": "device", "interface": "usb"}],
        security=FakeSecurity(adb="info", fastboot="info", status="blocked"),
    )
    health = dashboard.health()
    assert health["score"] is None
    assert health["status"] == "unavailable"
    assert {item["name"]: item["status"] for item in health["checks"]}[
        "Local Service"
    ] == "failed"


def test_telemetry_ignores_unavailable_evidence(db_path, monkeypatch):
    add_diagnostics(
        db_path, status="warning",
        evidence=[
            {
                "name": "battery_temperature_c", "value": None,
                "status": "unavailable", "source": "dumpsys battery",
            },
            {
                "name": "cpu_utilisation_percent_since_boot", "value": "not-a-number",
                "status": "error", "source": "dumpsys cpuinfo",
            },
        ],
    )
    performance = service(db_path, monkeypatch).performance()
    assert performance["status"] == "no_data"
    assert all(not values for values in performance["series"].values())


# ------------------------------------------------------------------ API/RBAC
def test_dashboard_api_enforces_authentication_and_validates_periods(api, db_path):
    status, payload = request(api, "/api/dashboard")
    assert status == 200
    assert payload["kpis"]["firmware_packages"]["value"] == 0
    assert payload["device"]["connected"] is False

    security = SecurityWorkspaceService(db_path)
    security.bootstrap_admin(username="admin", password=PASSWORD)
    status, payload = request(api, "/api/dashboard")
    assert status == 403 and "authentication is required" in payload["error"]

    status, login = request(api, "/api/auth/login", {
        "username": "admin", "password": PASSWORD,
    })
    assert status == 200
    token = login["token"]
    status, payload = request(api, "/api/dashboard?days=7", token=token)
    assert status == 200 and payload["firmware_analytics"]["period"]["selected"] == 7
    status, payload = request(api, "/api/dashboard?days=15", token=token)
    assert status == 400 and "must be one of" in payload["error"]
    status, payload = request(api, "/api/dashboard/firmware?page_size=500", token=token)
    assert status == 200 and payload["page_size"] == 50
    status, payload = request(api, "/api/dashboard/unknown", token=token)
    assert status == 404 and "unknown dashboard endpoint" in payload["error"]


# ---------------------------------------------------------------------- UI
def test_dashboard_ui_is_integrated_and_contains_no_screenshot_values():
    html = ui_source()

    assert 'data-goto="dashboard"' in html
    assert 'id="dashboard"' in html
    assert "Professional Android Servicing • Diagnostics • Firmware Intelligence" in html
    assert "Connected Android Device" in html
    assert "Firmware Repository Analytics" in html
    assert "Performance Trends" in html
    assert "Diagnostic Summary" in html
    assert 'id="dash-quick-import"' in html
    assert 'id="dash-quick-diagnostics"' in html
    assert 'id="dash-fw-sort"' in html and 'id="dash-fw-order"' in html
    assert "/api/dashboard?" in html and "X-Session-Token" in html
    assert "data-dash-permission=\"diagnostics.run\"" in html
    assert "<iframe" not in html.lower()
    assert "@media (max-width: 900px)" in html

    # Screenshot-only values must not be rendered as static dashboard content.
    # Match rendered text nodes so CSS hex colours such as #0b1220 are ignored.
    assert re.search(r">\s*(?:248|220)\s*<", html) is None
    for value in ("88.7%", "32.3%", "14:32", "SM-A14 (A145F)"):
        assert value not in html, f"screenshot value {value!r} leaked into the UI"


def test_browser_dom_selectors_and_table_helper_are_valid():
    html = ui_source()

    defined_ids = set(re.findall(r'\bid="([^"]+)"', html))
    referenced_ids = set(re.findall(r'\$\("#([A-Za-z0-9_-]+)"\)', html))
    assert not (referenced_ids - defined_ids), (
        f"browser references missing DOM ids: {sorted(referenced_ids - defined_ids)}"
    )
    # The table renderer lives in the modular JavaScript entry point, not HTML.
    app_js = (ROOT / "app" / "api" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'const body = table.tagName === "TBODY"' in app_js
    assert ': table.querySelector("tbody");' in app_js
