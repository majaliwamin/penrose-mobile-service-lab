from app.models.firmware import (
    ArchiveStatus,
    CompatibilityAssessment,
    CompatibilityStatus,
    FirmwareFormat,
    SourceClassification,
)
from app.services.firmware import FirmwareRepository
from app.services.firmware.schemas import (
    FirmwareMetadata,
    FormatIdentification,
    IntegrityResult,
)


def _identification():
    return FormatIdentification(format=FirmwareFormat.ZIP, confidence="high")


def _integrity(sha="a" * 64):
    result = IntegrityResult(
        sha256=sha, file_size=1024, archive_status=ArchiveStatus.VALID, hash_calculated=True
    )
    result.contents = ["system.img"]
    result.partitions = ["system"]
    return result


def _metadata(model="CK8"):
    return FirmwareMetadata(
        manufacturer="Tecno", exact_model=model, codename="ck8",
        android_version="13", region="GL", chipset_model="mt6789",
    )


def test_add_and_persist(tmp_path, isolated_data_dir):
    db = isolated_data_dir / "repo.sqlite3"
    repo = FirmwareRepository(db)
    source = tmp_path / "TECNO-CK8.zip"
    source.write_bytes(b"x" * 1024)

    package = repo.add(
        source, _metadata(), _identification(), _integrity(),
        source_url="https://example.invalid/fw.zip",
        source_classification=SourceClassification.OEM,
    )
    assert package["id"] == 1
    assert package["manufacturer"] == "Tecno"
    assert package["sha256"] == "a" * 64

    reopened = FirmwareRepository(db)
    rows = reopened.list(search="ck8")
    assert len(rows) == 1
    assert rows[0]["region"] == "GL"


def test_filters_and_sort(tmp_path, isolated_data_dir):
    db = isolated_data_dir / "repo.sqlite3"
    repo = FirmwareRepository(db)
    for index, (model, android, region) in enumerate([
        ("CK8", "13", "GL"), ("KI5q", "14", "EU"), ("X6833B", "13", "GL")
    ]):
        path = tmp_path / f"firmware{index}.zip"
        path.write_bytes(b"x")
        repo.add(
            path, _metadata(model), _identification(),
            _integrity(sha=str(index) * 64),
        )
        # patch filter fields directly through a second add would be awkward;
        # use update via SQLAlchemy for the test fixture only.
        from app.core.database import get_session
        from app.models.firmware import FirmwarePackage

        with get_session(db) as session:
            row = session.get(FirmwarePackage, index + 1)
            row.android_version = android
            row.region = region
            session.commit()

    assert len(repo.list(manufacturer="Tecno")) == 3
    assert len(repo.list(android_version="13")) == 2
    assert len(repo.list(region="GL")) == 2
    assert len(repo.list(package_format="ZIP")) == 3
    assert len(repo.list(search="X6833")) == 1


def test_duplicate_hash_lookup(tmp_path, isolated_data_dir):
    repo = FirmwareRepository(isolated_data_dir / "repo.sqlite3")
    path = tmp_path / "firmware.zip"
    path.write_bytes(b"x")
    first = repo.add(path, _metadata(), _identification(), _integrity())
    duplicate = repo.find_by_hash("a" * 64)
    assert duplicate["id"] == first["id"]
    assert repo.find_by_hash("a" * 64, exclude_id=first["id"]) is None


def test_compatibility_persisted(tmp_path, isolated_data_dir):
    repo = FirmwareRepository(isolated_data_dir / "repo.sqlite3")
    path = tmp_path / "firmware.zip"
    path.write_bytes(b"x")
    package = repo.add(path, _metadata(), _identification(), _integrity())
    assessment = CompatibilityAssessment(
        status=CompatibilityStatus.POSSIBLY_COMPATIBLE, reasons=["region mismatch"]
    )
    updated = repo.set_compatibility(package["id"], assessment)
    assert updated["compatibility_assessment"] == "POSSIBLY COMPATIBLE"
    assert "region mismatch" in updated["compatibility_explanation"]

    overview = repo.overview()
    assert overview["total"] == 1
    assert overview["verified"] == 0
    assert overview["corrupted_or_incomplete"] == 0
