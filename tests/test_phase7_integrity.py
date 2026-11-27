import hashlib
import zipfile

import pytest
from fixtures import make_sparse, make_tar, make_zip

from app.models.firmware import ArchiveStatus
from app.services.firmware import (
    FirmwareFormatDetector,
    FirmwareIntegrityEngine,
    safe_extract,
)


def test_sha256_calculation(tmp_path):
    path = tmp_path / "file.bin"
    path.write_bytes(b"abc")
    engine = FirmwareIntegrityEngine()
    sha256, md5, size = engine.compute_hashes(path)
    assert sha256 == hashlib.sha256(b"abc").hexdigest()
    assert md5 == hashlib.md5(b"abc").hexdigest()
    assert size == 3


def test_valid_zip_inspection(tmp_path):
    path = make_zip(tmp_path / "firmware.zip", {"system.img": b"x" * 100, "boot.img": b"boot"})
    result = FirmwareIntegrityEngine().inspect(path, FirmwareFormatDetector().detect(path))
    assert result.archive_status == ArchiveStatus.VALID
    assert result.hash_calculated
    assert result.signature_verified is None
    assert any("does not prove authenticity" in note for note in result.notes)
    assert any("boot.img" in entry for entry in result.partitions)


def test_corrupted_and_incomplete_zip(tmp_path):
    detector = FirmwareFormatDetector()
    complete = tmp_path / "complete.zip"
    with zipfile.ZipFile(complete, "w", zipfile.ZIP_STORED) as archive:
        archive.writestr("a.txt", b"hello world")
    corrupted = tmp_path / "corrupt.zip"
    corrupted.write_bytes(complete.read_bytes().replace(b"hello world", b"jello world"))
    result = FirmwareIntegrityEngine().inspect(corrupted, detector.detect(corrupted))
    assert result.archive_status == ArchiveStatus.INVALID

    truncated = tmp_path / "truncated.zip"
    truncated.write_bytes(complete.read_bytes()[:-40])
    result = FirmwareIntegrityEngine().inspect(truncated, detector.detect(truncated))
    assert result.archive_status == ArchiveStatus.INCOMPLETE


def test_path_traversal_is_rejected(tmp_path):
    path = make_zip(tmp_path / "evil.zip", {"../escape.txt": b"x"})
    result = FirmwareIntegrityEngine().inspect(path, FirmwareFormatDetector().detect(path))
    assert result.archive_status == ArchiveStatus.INVALID
    assert any("path traversal" in check.name for check in result.checks)

    with pytest.raises(ValueError, match="unsafe archive path"):
        safe_extract(path, tmp_path / "out")


def test_safe_extract_valid_tar(tmp_path):
    path = make_tar(tmp_path / "firmware.tar", {"folder/boot.img": b"boot"})
    destination = safe_extract(path, tmp_path / "extracted")
    assert (destination / "folder" / "boot.img").read_bytes() == b"boot"


def test_tar_md5_mismatch_detected(tmp_path):
    path = make_tar(tmp_path / "firmware.tar.md5", {"system.img": b"x"})
    with open(path, "ab") as handle:
        handle.write(b"0" * 32 + b"  firmware.tar\n")
    result = FirmwareIntegrityEngine().inspect(path, FirmwareFormatDetector().detect(path))
    assert result.archive_status == ArchiveStatus.INVALID
    assert any(check.name == "embedded MD5" and not check.ok for check in result.checks)


def test_sparse_truncation_detected(tmp_path):
    path = make_sparse(tmp_path / "super.img")
    result = FirmwareIntegrityEngine().inspect(path, FirmwareFormatDetector().detect(path))
    assert result.archive_status == ArchiveStatus.VALID

    truncated = tmp_path / "bad.img"
    truncated.write_bytes(path.read_bytes()[:-6])
    result = FirmwareIntegrityEngine().inspect(truncated, FirmwareFormatDetector().detect(truncated))
    assert result.archive_status == ArchiveStatus.INCOMPLETE


def test_expected_hash_comparison(tmp_path):
    path = tmp_path / "firmware.bin"
    path.write_bytes(b"abc")
    result = FirmwareIntegrityEngine().inspect(path, expected_sha256=hashlib.sha256(b"abc").hexdigest())
    assert result.hash_matched_reference is True
    assert result.signature_verified is None
