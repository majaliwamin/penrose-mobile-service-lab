import hashlib

from fixtures import make_zip

from app.models.firmware import ArchiveStatus, SourceClassification
from app.services.firmware import FirmwareImporter, FirmwareRepository


def test_guided_import_workflow(tmp_path, isolated_data_dir):
    path = make_zip(
        tmp_path / "TECNO-CK8-Android13-MT6789-GL.zip",
        {"system/build.prop": "ro.product.manufacturer: [Tecno]\nro.product.model: [CK8]\n", "boot.img": b"boot"},
    )
    importer = FirmwareImporter(isolated_data_dir / "repo.sqlite3")
    report = importer.import_file(
        path, source_url="https://example.invalid/fw.zip",
        source_classification=SourceClassification.OEM,
    )
    assert [step.step for step in report.steps] == [
        "select firmware file", "detect package format", "calculate SHA-256",
        "extract available metadata", "identify manufacturer/model candidates",
        "validate archive integrity", "check for duplicates",
        "record source and trust classification", "save package metadata",
        "generate import report",
    ]
    assert report.format.value == "ZIP"
    assert report.integrity.sha256 == hashlib.sha256(path.read_bytes()).hexdigest()
    assert report.integrity.archive_status == ArchiveStatus.VALID
    assert report.metadata.manufacturer == "Tecno"
    assert report.repository_id == 1
    assert "does not prove authenticity" in report.summary.lower() or "not verified" in report.summary.lower()

    repository = FirmwareRepository(isolated_data_dir / "repo.sqlite3")
    row = repository.get(1)
    assert row["source_classification"] == "oem"
    assert row["archive_status"] == "valid"


def test_duplicate_detection_and_audit(tmp_path, isolated_data_dir):
    path = make_zip(tmp_path / "firmware.zip", {"a.txt": b"x"})
    importer = FirmwareImporter(isolated_data_dir / "repo.sqlite3")
    first = importer.import_file(path)
    second = importer.import_file(path)
    assert first.duplicate_of is None
    assert second.duplicate_of == first.repository_id
    assert "Duplicate" in second.steps[6].detail or "duplicate" in second.steps[6].detail

    from app.core.audit import AuditService
    events = AuditService(isolated_data_dir / "repo.sqlite3").recent()
    assert any(event["action"] == "firmware.import" for event in events)


def test_unsupported_and_incomplete(tmp_path, isolated_data_dir):
    importer = FirmwareImporter(isolated_data_dir / "repo.sqlite3")

    unsupported = tmp_path / "mystery.xyz"
    unsupported.write_bytes(b"random bytes")
    report = importer.import_file(unsupported, save=False)
    assert report.format.value == "UNSUPPORTED"
    assert report.integrity.archive_status == ArchiveStatus.UNSUPPORTED
    assert report.repository_id is None

    partial = tmp_path / "firmware.zip.part"
    partial.write_bytes(b"PK\x03\x04incomplete")
    report = importer.import_file(partial, save=False)
    assert report.integrity.archive_status == ArchiveStatus.INCOMPLETE

    missing = importer.import_file(tmp_path / "does-not-exist.zip")
    assert missing.steps[0].status == "FAILED"
    assert "aborted" in missing.summary.lower()
