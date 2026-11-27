from app.engines.android_diagnostics.models import (
    AndroidDeviceSnapshot,
    DiagnosticReport,
)
from app.models.firmware import ArchiveStatus, CompatibilityStatus
from app.services.firmware import CompatibilityEngine
from app.services.firmware.schemas import DeviceContext


def _device(**overrides):
    values = {
        "manufacturer": "Tecno", "model": "CK8", "product_name": "CK8", "codename": "ck8",
        "build_fingerprint": "TECNO/CK8/TECNO:13/ABC:user/release-keys",
        "android_version": "13", "security_patch_level": "2024-05-01",
        "hardware_revision": "mt6789", "chipset_model": "MediaTek (software-property hint)",
        "region": "GL",
    }
    values.update(overrides)
    return DeviceContext(**values)


def _firmware(**overrides):
    values = {
        "manufacturer": "Tecno", "exact_model": "CK8", "codename": "ck8",
        "hardware_revision": "mt6789", "chipset_manufacturer": "MediaTek",
        "chipset_model": "mt6789", "android_version": "13",
        "build_fingerprint": "TECNO/CK8/TECNO:13/ABC:user/release-keys",
        "security_patch_level": "2024-05-01", "region": "GL",
        "archive_status": ArchiveStatus.VALID.value, "signature_status": "unavailable",
    }
    values.update(overrides)
    return values


def test_compatible_result():
    assessment = CompatibilityEngine().compare(_device(), _firmware())
    assert assessment.status == CompatibilityStatus.COMPATIBLE
    assert any("Model matches" in reason for reason in assessment.reasons)
    assert not assessment.critical_missing


def test_manufacturer_only_is_never_enough():
    assessment = CompatibilityEngine().compare(_device(), _firmware(exact_model="KI5q", codename="ki5q"))
    assert assessment.status == CompatibilityStatus.INCOMPATIBLE
    assert any("Model mismatch" in reason for reason in assessment.reasons)


def test_codename_mismatch_is_incompatible():
    assessment = CompatibilityEngine().compare(_device(), _firmware(codename="ki5q"))
    assert assessment.status == CompatibilityStatus.INCOMPATIBLE


def test_missing_critical_information_is_insufficient():
    context = _device(codename=None, hardware_revision=None, region=None)
    assessment = CompatibilityEngine().compare(context, _firmware(exact_model="CK8"))
    assert assessment.status == CompatibilityStatus.INSUFFICIENT_INFORMATION
    assert "connected device region" in assessment.critical_missing


def test_region_mismatch_is_possibly_compatible_not_recommended():
    assessment = CompatibilityEngine().compare(_device(), _firmware(region="EU"))
    assert assessment.status == CompatibilityStatus.POSSIBLY_COMPATIBLE
    assert any("Region mismatch" in reason for reason in assessment.reasons)


def test_older_android_and_patch_are_warnings():
    assessment = CompatibilityEngine().compare(
        _device(), _firmware(android_version="12", security_patch_level="2023-01-01")
    )
    assert assessment.status == CompatibilityStatus.POSSIBLY_COMPATIBLE
    assert any("older" in reason.lower() for reason in assessment.reasons)
    assert any("downgrade" in reason.lower() for reason in assessment.reasons)


def test_invalid_archive_is_incompatible():
    assessment = CompatibilityEngine().compare(_device(), _firmware(archive_status=ArchiveStatus.INVALID.value))
    assert assessment.status == CompatibilityStatus.INCOMPATIBLE


def test_phase6_report_integration():
    report = DiagnosticReport.create(AndroidDeviceSnapshot(
        serial="TEST123", manufacturer="Tecno", model="CK8", device="ck8",
        android_release="13", security_patch_level="2024-05-01",
        hardware_platform="mt6789", build_fingerprint="TECNO/CK8/GL:13/ABC:user/release-keys",
    ))
    context = DeviceContext.from_report(report)
    assert context.serial == "TEST123"
    assert context.codename == "ck8"
    assert context.region == "GL"

    assessment = CompatibilityEngine().compare_with_phase6_report(
        report, _firmware(region="GL", build_fingerprint="TECNO/CK8/GL:13/ABC:user/release-keys")
    )
    assert assessment.status == CompatibilityStatus.COMPATIBLE
