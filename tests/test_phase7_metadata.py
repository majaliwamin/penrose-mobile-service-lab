from fixtures import make_tar, make_zip

from app.services.firmware import FirmwareFormatDetector, FirmwareMetadataExtractor


def test_metadata_from_realistic_filename(tmp_path):
    path = tmp_path / "SM-A125FXXU3BWL2_AP_OXA_BWL2_MID.tar.md5"
    meta = FirmwareMetadataExtractor().extract(path, FirmwareFormatDetector().detect(path))
    assert meta.manufacturer == "Samsung"
    assert meta.exact_model == "SM-A125F"
    assert meta.region == "OXA"
    assert meta.build_number


def test_metadata_from_tecno_filename(tmp_path):
    path = tmp_path / "TECNO-CK8-Android13-MT6789-GL-20240115.zip"
    meta = FirmwareMetadataExtractor().extract(path, FirmwareFormatDetector().detect(path))
    assert meta.manufacturer == "Tecno"
    assert meta.codename or meta.exact_model
    assert meta.android_version == "13"
    assert meta.chipset_manufacturer == "MediaTek"
    assert meta.region == "GL"
    assert meta.release_date == "2024-01-15"


def test_metadata_from_embedded_build_prop(tmp_path):
    build_prop = (
        "ro.product.manufacturer: [Infinix]\n"
        "ro.product.model: [X6833B]\n"
        "ro.product.device: [Infinix-X6833B]\n"
        "ro.build.version.release: [14]\n"
        "ro.build.version.security_patch: [2024-05-01]\n"
        "ro.build.fingerprint: [Infinix/X6833B/Infinix:14/ABC:user/release-keys]\n"
    )
    path = make_zip(tmp_path / "firmware.zip", {"system/build.prop": build_prop, "boot.img": b"boot"})
    meta = FirmwareMetadataExtractor().extract(path, FirmwareFormatDetector().detect(path))
    assert meta.manufacturer == "Infinix"
    assert meta.exact_model == "X6833B"
    assert meta.codename == "Infinix-X6833B"
    assert meta.android_version == "14"
    assert meta.security_patch_level == "2024-05-01"
    assert meta.build_fingerprint
    assert any("build.prop" in source for source in meta.sources)


def test_metadata_missing_gracefully(tmp_path):
    path = make_tar(tmp_path / "unknown.tar", {"readme.txt": b"nothing useful"})
    meta = FirmwareMetadataExtractor().extract(path, FirmwareFormatDetector().detect(path))
    assert meta.manufacturer is None
    assert meta.exact_model is None
    assert meta.candidates == {}
