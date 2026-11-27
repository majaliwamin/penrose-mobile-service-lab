"""Deterministic device/firmware compatibility assessment.

This engine never flashes, unlocks or modifies a device. It only produces an
explainable report. No model, heuristic or AI output can override these rules.
"""

import re
from typing import Any

from app.models.firmware import (
    ArchiveStatus,
    CompatibilityAssessment,
    CompatibilityStatus,
)
from app.services.firmware.schemas import DeviceContext

MANUFACTURER_ALIASES = {
    "sec": "samsung", "samsung": "samsung",
    "tecno": "tecno", "infinix": "infinix",
    "xiaomi": "xiaomi", "mi": "xiaomi", "redmi": "redmi", "poco": "redmi",
    "oppo": "oppo", "oneplus": "oppo", "realme": "oppo",
    "vivo": "vivo", "iqoo": "vivo",
}
MULTI_REGION = {"GLOBAL", "OXA", "XX", "ALL", "OPEN", "SEA"}


def _norm(value):
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()


def _manufacturer(value):
    if not value:
        return None
    return MANUFACTURER_ALIASES.get(str(value).strip().lower(), str(value).strip().lower())


def _version_number(value):
    match = re.search(r"(\d+(?:\.\d+)?)", str(value or ""))
    if not match:
        return None
    try:
        return float(match.group(1))
    except ValueError:
        return None


def _patch_key(value):
    nums = re.findall(r"\d+", str(value or ""))
    if len(nums) < 2:
        return None
    return (int(nums[0]), int(nums[1]))


class CompatibilityEngine:
    def compare(self, device: DeviceContext, firmware: Any, integrity: Any = None) -> CompatibilityAssessment:
        data = firmware.to_dict() if hasattr(firmware, "to_dict") else dict(firmware)
        reasons = []
        critical = []
        warnings = []
        evidence = {
            "device_manufacturer": device.manufacturer,
            "firmware_manufacturer": data.get("manufacturer"),
            "device_model": device.model,
            "firmware_model": data.get("exact_model"),
            "device_codename": device.codename,
            "firmware_codename": data.get("codename"),
            "device_hardware": device.hardware_revision,
            "firmware_hardware": data.get("hardware_revision"),
            "device_region": device.region,
            "firmware_region": data.get("region"),
        }

        archive_status = (
            integrity.archive_status.value if hasattr(integrity, "archive_status") and hasattr(integrity.archive_status, "value")
            else data.get("archive_status") or str(getattr(integrity, "archive_status", "") or "")
        )
        if archive_status in (ArchiveStatus.INVALID.value, ArchiveStatus.INCOMPLETE.value):
            return CompatibilityAssessment(
                status=CompatibilityStatus.INCOMPATIBLE,
                reasons=[f"Firmware archive status is {archive_status}; it must not be used."],
                critical_missing=["usable firmware archive"],
                evidence=evidence,
            )
        if archive_status == ArchiveStatus.UNSUPPORTED.value:
            warnings.append("Firmware format is unsupported; structure could not be validated.")

        device_mfr = _manufacturer(device.manufacturer)
        firmware_mfr = _manufacturer(data.get("manufacturer"))
        if not device_mfr:
            critical.append("connected device manufacturer")
        if not firmware_mfr:
            critical.append("firmware manufacturer")
        if device_mfr and firmware_mfr:
            if device_mfr != firmware_mfr:
                return CompatibilityAssessment(
                    status=CompatibilityStatus.INCOMPATIBLE,
                    reasons=[f"Manufacturer mismatch: device is {device.manufacturer}, firmware is {data.get('manufacturer')}."],
                    critical_missing=[],
                    evidence=evidence,
                )
            reasons.append(f"Manufacturer matches: {device.manufacturer}.")

        device_model = _norm(device.model or device.product_name)
        firmware_model = _norm(data.get("exact_model"))
        if not device_model:
            critical.append("connected device model")
        if not firmware_model:
            critical.append("firmware model")
        if device_model and firmware_model:
            if device_model != firmware_model:
                return CompatibilityAssessment(
                    status=CompatibilityStatus.INCOMPATIBLE,
                    reasons=[f"Model mismatch: device is {device.model}, firmware targets {data.get('exact_model')}."],
                    critical_missing=[],
                    evidence=evidence,
                )
            reasons.append(f"Model matches: {device.model}.")

        device_codename = _norm(device.codename)
        firmware_codename = _norm(data.get("codename"))
        if device_codename and firmware_codename:
            if device_codename != firmware_codename:
                return CompatibilityAssessment(
                    status=CompatibilityStatus.INCOMPATIBLE,
                    reasons=[f"Codename mismatch: device is {device.codename}, firmware targets {data.get('codename')}."],
                    evidence=evidence,
                )
            reasons.append(f"Codename matches: {device.codename}.")
        elif not device_codename and not firmware_codename:
            critical.append("codename or hardware revision correspondence")

        device_hw = _norm(device.hardware_revision)
        firmware_hw = _norm(data.get("hardware_revision"))
        if device_hw and firmware_hw:
            if device_hw != firmware_hw:
                return CompatibilityAssessment(
                    status=CompatibilityStatus.INCOMPATIBLE,
                    reasons=[f"Hardware revision mismatch: device is {device.hardware_revision}, firmware targets {data.get('hardware_revision')}."],
                    evidence=evidence,
                )
            reasons.append(f"Hardware revision matches: {device.hardware_revision}.")

        from app.engines.android_diagnostics.engine import chipset_hint

        device_chip_text = str(device.chipset_model or "")
        firmware_chip_text = str(data.get("chipset_model") or "")
        device_family = chipset_hint({"ro.hardware": device_chip_text, "ro.soc.model": device_chip_text})
        firmware_family = chipset_hint({"ro.hardware": firmware_chip_text, "ro.soc.model": firmware_chip_text})
        if device_family and firmware_family:
            if device_family == firmware_family:
                reasons.append(f"Chipset family is consistent: {device_family.split(' ')[0]}.")
            else:
                warnings.append(
                    f"Chipset family mismatch: device suggests {device_family}, firmware suggests {firmware_family}."
                )
        elif device_chip_text and firmware_chip_text:
            warnings.append(
                f"Chipset comparison inconclusive: device reports {device_chip_text}, firmware suggests {firmware_chip_text}."
            )
        else:
            warnings.append("Chipset information unavailable on one side.")

        device_region = str(device.region or "").upper()
        firmware_region = str(data.get("region") or "").upper()
        if not device_region:
            critical.append("connected device region")
        if not firmware_region:
            critical.append("firmware region")
        if device_region and firmware_region:
            if firmware_region in MULTI_REGION:
                reasons.append(f"Firmware region {firmware_region} is multi-region/market-neutral.")
            elif device_region == firmware_region:
                reasons.append(f"Region matches: {device_region}.")
            else:
                warnings.append(f"Region mismatch: device is {device_region}, firmware is {firmware_region}.")

        device_android = _version_number(device.android_version)
        firmware_android = _version_number(data.get("android_version"))
        if device_android is None:
            warnings.append("Connected device Android version is unavailable.")
        elif firmware_android is None:
            warnings.append("Firmware Android version is unavailable.")
        elif firmware_android < device_android:
            warnings.append(
                f"Firmware Android version {data.get('android_version')} is older than device version {device.android_version}."
            )
        elif firmware_android > device_android:
            warnings.append(
                f"Firmware Android version {data.get('android_version')} is newer than device version {device.android_version}; confirm upgrade path."
            )
        else:
            reasons.append(f"Android version matches: {device.android_version}.")

        device_patch = _patch_key(device.security_patch_level)
        firmware_patch = _patch_key(data.get("security_patch_level"))
        if device_patch and firmware_patch:
            if firmware_patch < device_patch:
                warnings.append("Firmware security patch is older than the device patch; this would be a downgrade.")
            elif firmware_patch > device_patch:
                reasons.append("Firmware security patch is newer than the device patch.")
            else:
                reasons.append("Security patch level matches.")
        else:
            warnings.append("Security patch comparison unavailable; verify patch level from an authoritative source.")

        if device.build_fingerprint and data.get("build_fingerprint"):
            if _norm(device.build_fingerprint) == _norm(data.get("build_fingerprint")):
                reasons.append("Build fingerprint matches exactly.")
            else:
                warnings.append("Build fingerprints differ; this is common across regions and rebuilds but requires review.")
        else:
            warnings.append("Build fingerprint comparison unavailable.")

        if archive_status == ArchiveStatus.VALID.value:
            reasons.append("Archive structure and checksums passed validation.")
        elif archive_status in (None, "", ArchiveStatus.NOT_CHECKED.value):
            warnings.append("Archive integrity was not validated.")

        signature_status = str(data.get("signature_status") or "").lower()
        if signature_status == "verified":
            reasons.append("Cryptographic signature was verified.")
        else:
            reasons.append(
                "Cryptographic signature verification is unavailable; hash calculation is not proof of authenticity."
            )

        if critical:
            return CompatibilityAssessment(
                status=CompatibilityStatus.INSUFFICIENT_INFORMATION,
                reasons=reasons + warnings,
                critical_missing=sorted(set(critical)),
                evidence=evidence,
            )
        if warnings:
            return CompatibilityAssessment(
                status=CompatibilityStatus.POSSIBLY_COMPATIBLE,
                reasons=reasons + warnings,
                evidence=evidence,
            )
        if not reasons:
            reasons.append("No contradictory evidence, but no positive identity match was established.")
            return CompatibilityAssessment(
                status=CompatibilityStatus.INSUFFICIENT_INFORMATION,
                reasons=reasons,
                critical_missing=["positive identity evidence"],
                evidence=evidence,
            )
        reasons.append("No critical model, hardware or regional conflicts detected.")
        return CompatibilityAssessment(
            status=CompatibilityStatus.COMPATIBLE,
            reasons=reasons,
            evidence=evidence,
        )

    def compare_with_phase6_report(self, report, firmware, integrity=None):
        return self.compare(DeviceContext.from_report(report), firmware, integrity)
