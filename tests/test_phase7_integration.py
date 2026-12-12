import sqlite3
from pathlib import Path

import pytest
from alembic.config import Config
from fixtures import make_zip

from alembic import command
from app.models.firmware import FirmwareFormat
from app.services.firmware import FirmwareRepository, FirmwareWorkspaceService
from app.services.firmware.schemas import (
    FirmwareMetadata,
    FormatIdentification,
    IntegrityResult,
)


def test_alembic_migration_creates_tables(tmp_path):
    db = tmp_path / "migrated.sqlite3"
    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["url"] = f"sqlite:///{db}"
    command.upgrade(cfg, "head")

    connection = sqlite3.connect(db)
    tables = {row[0] for row in connection.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    connection.close()
    assert "firmware_packages" in tables
    assert "audit_events" in tables

    # Running twice must be safe and must not destroy records.
    command.upgrade(cfg, "head")
    connection = sqlite3.connect(db)
    count = connection.execute("SELECT COUNT(*) FROM firmware_packages").fetchone()[0]
    connection.close()
    assert count == 0


def test_alembic_migration_preserves_existing_records(tmp_path):
    db = tmp_path / "existing.sqlite3"
    source = tmp_path / "existing.zip"
    source.write_bytes(b"existing firmware")
    repository = FirmwareRepository(db)
    repository.add(
        source,
        FirmwareMetadata(manufacturer="Tecno", exact_model="CK8"),
        FormatIdentification(format=FirmwareFormat.ZIP, confidence="high"),
        IntegrityResult(sha256="b" * 64, file_size=source.stat().st_size),
    )

    cfg = Config(str(Path(__file__).resolve().parents[1] / "alembic.ini"))
    cfg.attributes["url"] = f"sqlite:///{db}"
    command.upgrade(cfg, "head")

    rows = FirmwareRepository(db).list()
    assert len(rows) == 1
    assert rows[0]["exact_model"] == "CK8"

    connection = sqlite3.connect(db)
    version = connection.execute("SELECT version_num FROM alembic_version").fetchone()[0]
    connection.close()
    assert version == "010_verified_identity_emails"


def test_workspace_import_inspect_compare(tmp_path, isolated_data_dir):
    path = make_zip(
        tmp_path / "TECNO-CK8-Android13-GL.zip",
        {"system/build.prop": "ro.product.manufacturer: [Tecno]\nro.product.model: [CK8]\n", "boot.img": b"boot"},
    )
    service = FirmwareWorkspaceService(isolated_data_dir / "repo.sqlite3")
    report = service.import_file(path)
    inspected = service.inspect(report.repository_id)
    assert inspected["metadata"]["manufacturer"] == "Tecno"
    assert inspected["verification"]["signature_status"] == "unavailable"
    assert "calculated SHA-256 does not establish authenticity" in inspected["verification"]["authenticity_claim"]

    from app.engines.android_diagnostics.models import (
        AndroidDeviceSnapshot,
        DiagnosticReport,
    )

    device = DiagnosticReport.create(AndroidDeviceSnapshot(
        serial="TEST123", manufacturer="Tecno", model="CK8", device="ck8",
        android_release="13", hardware_platform="mt6789",
        build_fingerprint="TECNO/CK8/GL:13/ABC:user/release-keys",
    ))
    assessment = service.compare(device, report.repository_id)
    assert assessment.status.value in {
        "COMPATIBLE", "POSSIBLY COMPATIBLE", "INCOMPATIBLE", "INSUFFICIENT INFORMATION"
    }
    assert service.inspect(report.repository_id)["compatibility"] is not None


def test_phase6_tests_remain_importable():
    from app.engines.android_diagnostics import (
        AndroidDiagnosticEngine,
        chipset_hint,
        parse_battery,
        parse_properties,
    )

    assert parse_properties("[ro.product.model]: [CK8]")["ro.product.model"] == "CK8"
    assert parse_battery("level: 12")["level"] == "12"
    assert chipset_hint({"ro.hardware": "mt6789"}).startswith("MediaTek")
    assert AndroidDiagnosticEngine


def test_pyside6_ui_imports_when_available():
    pytest.importorskip("PySide6")
    from app.ui.main_window import PenroseMainWindow

    assert PenroseMainWindow
