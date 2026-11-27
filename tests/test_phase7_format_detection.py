import gzip

from fixtures import make_payload, make_sparse, make_tar, make_zip

from app.models.firmware import FirmwareFormat
from app.services.firmware import FirmwareFormatDetector


def test_detect_zip_and_ota(tmp_path):
    detector = FirmwareFormatDetector()
    plain = make_zip(tmp_path / "firmware.zip", {"system.img": b"x" * 16})
    assert detector.detect(plain).format == FirmwareFormat.ZIP

    ota = make_zip(tmp_path / "ota.zip", {"payload.bin": b"payload", "META-INF/com/google/android/update-binary": b""})
    identification = detector.detect(ota)
    assert identification.format == FirmwareFormat.OTA
    assert any("payload" in reason.lower() for reason in identification.reasons)


def test_detect_tar_tar_md5_samsung_and_tgz(tmp_path):
    detector = FirmwareFormatDetector()
    tar_path = make_tar(tmp_path / "firmware.tar", {"boot.img": b"x"})
    assert detector.detect(tar_path).format == FirmwareFormat.TAR

    md5_path = tmp_path / "SM-A125FXXU3BWL2_AP_OXA_BWL2_MID.tar.md5"
    make_tar(md5_path, {"AP_SM-A125F.tar.md5": b"x"})
    assert detector.detect(md5_path).format == FirmwareFormat.TAR_MD5

    samsung_path = make_tar(tmp_path / "combo.tar", {"BL_SM-S918B.tar.md5": b"x", "AP.tar.md5": b"y"})
    assert detector.detect(samsung_path).format == FirmwareFormat.SAMSUNG

    tgz = tmp_path / "firmware.tgz"
    with gzip.open(tgz, "wb") as handle:
        handle.write(tar_path.read_bytes())
    assert detector.detect(tgz).format == FirmwareFormat.TGZ


def test_detect_sparse_partition_payload_and_gz(tmp_path):
    detector = FirmwareFormatDetector()
    sparse = make_sparse(tmp_path / "system.img")
    assert detector.detect(sparse).format == FirmwareFormat.SPARSE_IMG

    boot = tmp_path / "boot.img"
    boot.write_bytes(b"\x00" * 4096)
    identification = detector.detect(boot)
    assert identification.format == FirmwareFormat.PARTITION_IMAGE
    assert identification.partition_role == "boot"

    payload = make_payload(tmp_path / "payload.bin")
    assert detector.detect(payload).format == FirmwareFormat.PAYLOAD_BIN

    gz_path = tmp_path / "firmware.gz"
    with gzip.open(gz_path, "wb") as handle:
        handle.write(b"hello")
    assert detector.detect(gz_path).format == FirmwareFormat.GZ


def test_unsupported_format(tmp_path):
    path = tmp_path / "mystery.xyz"
    path.write_bytes(b"not a firmware package")
    identification = FirmwareFormatDetector().detect(path)
    assert identification.format == FirmwareFormat.UNSUPPORTED
    assert identification.confidence == "low"
