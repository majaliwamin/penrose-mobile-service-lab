"""Preflight validation for controlled Android repair workflows."""

import hashlib
import json
import re
from datetime import UTC, datetime
from pathlib import Path

from app.engines.android_diagnostics.engine import is_valid_serial
from app.models.firmware import ArchiveStatus, CompatibilityStatus, SignatureStatus
from app.services.diagnostics.redaction import mask_identifier, snippet
from app.services.firmware.integrity import FirmwareIntegrityEngine
from app.services.firmware.schemas import DeviceContext

from .action_catalog import (
    ALLOWED_SOURCE_CLASSIFICATIONS,
    RepairOperationError,
    get_operation,
)

REQUIRED_ASSERTIONS = {
    "owner_authorised": "Owner authorisation confirmed",
    "mdm_not_managed": "Device is not MDM-managed by another organisation",
    "frp_clear": "No FRP/ownership lock is being bypassed",
    "backup_complete": "Backup or data-loss acceptance acknowledged",
    "device_identity_verified": "Device identity at bench matches the plan",
}
MIN_BATTERY_PERCENT = 35
MULTI_REGION = {"GLOBAL", "OXA", "XX", "ALL", "OPEN", "SEA"}


def _now():
    return datetime.now(UTC).isoformat()


def _norm(value):
    return re.sub(r"[^A-Za-z0-9]", "", str(value or "")).upper()


def _plan_dict(plan):
    return plan.to_dict() if hasattr(plan, "to_dict") else dict(plan)


def device_context_from_session(session_data):
    """Build a Phase 7 ``DeviceContext`` from a Phase 8 session snapshot."""
    device = (session_data or {}).get("device") or {}
    fields = device.get("fields") or {}

    def value(name):
        item = fields.get(name) or {}
        return item.get("value") if item.get("status") in {"detected", "inferred", "manual"} else None

    fingerprint = value("build_fingerprint")
    return DeviceContext(
        manufacturer=value("manufacturer"),
        model=value("model") or value("product_name"),
        product_name=value("product_name"),
        codename=value("codename") or value("device"),
        build_fingerprint=fingerprint,
        android_version=value("android_version"),
        security_patch_level=value("security_patch_level"),
        hardware_revision=value("hardware_revision"),
        chipset_manufacturer=None,
        chipset_model=value("soc") or value("chipset_family"),
        region=value("region"),
        serial=device.get("serial"),
    )


def _battery_percent(session_data):
    fields = ((session_data or {}).get("device") or {}).get("fields") or {}
    raw = (fields.get("battery_level_percent") or {}).get("value")
    match = re.search(r"(\d+)", str(raw or ""))
    return int(match.group(1)) if match else None


class PreflightValidator:
    """Produce a deterministic, evidence-backed pass/block preflight report."""

    def __init__(self, diagnostics=None, firmware=None, command_gateway=None):
        self.diagnostics = diagnostics
        self.firmware = firmware
        self.command_gateway = command_gateway

    def _check(self, checks, name, status, detail, evidence=None):
        checks.append({
            "name": name,
            "status": status,
            "detail": snippet(detail),
            "evidence": evidence or {},
            "timestamp": _now(),
        })
        return status

    def validate(self, plan, session_data, serial, assertions=None, devices=None, device_errors=None):
        data = _plan_dict(plan)
        plan_id = data.get("id")
        actions = data.get("actions") or []
        operations = []
        for action in actions:
            operations.append((get_operation(action["operation_id"]), action))
        checks: list[dict] = []
        blockers: list[str] = []
        warnings: list[str] = list(data.get("warnings") or [])
        assertions = {key: bool((assertions or {}).get(key)) for key in REQUIRED_ASSERTIONS}

        serial = str(serial or "")
        serial_digest = hashlib.sha256(serial.encode("utf-8", errors="replace")).hexdigest()
        self._check(
            checks, "device_serial_format",
            "pass" if is_valid_serial(serial) else "blocked",
            "Serial passed format validation." if is_valid_serial(serial) else "Serial failed format validation.",
            {"serial": mask_identifier(serial)},
        )
        if not is_valid_serial(serial):
            blockers.append("Device serial is invalid or missing.")
        serial_ok = serial_digest == data.get("device_serial_digest")
        self._check(
            checks, "serial_plan_binding",
            "pass" if serial_ok else "blocked",
            "Device matches the serial digest bound to this plan." if serial_ok
            else "Device does not match the serial digest bound to this plan.",
            {"expected": data.get("device_serial_digest"), "observed": serial_digest},
        )
        if not serial_ok:
            blockers.append("Device does not match the plan's serial digest.")

        missing_assertions = [label for key, label in REQUIRED_ASSERTIONS.items() if not assertions[key]]
        self._check(
            checks, "technician_assertions",
            "pass" if not missing_assertions else "blocked",
            "All ownership, FRP/MDM and backup assertions were explicitly acknowledged."
            if not missing_assertions else "Missing assertions: " + "; ".join(missing_assertions),
            {"assertions": assertions},
        )
        if missing_assertions:
            blockers.append("Required technician assertions were not acknowledged.")

        tools = {op.executable: self.command_gateway.available(op.executable) for op, _ in operations}
        for executable, available in tools.items():
            self._check(
                checks, f"tool.{executable}",
                "pass" if available else "blocked",
                f"{executable} was found." if available else f"{executable} is unavailable.",
                {"executable": executable},
            )
            if not available:
                blockers.append(f"{executable} is unavailable.")

        mode_by_interface = {}
        for item in devices or []:
            mode_by_interface[str(item.get("serial"))] = str(item.get("mode") or "unknown")
        observed = mode_by_interface.get(serial)
        for op, _ in operations:
            allowed = observed is not None and observed.lower() in op.allowed_modes
            self._check(
                checks, f"mode.{op.id}",
                "pass" if allowed else "blocked",
                f"Device mode {observed or 'not detected'} is accepted for {op.id}."
                if allowed else f"Device mode {observed or 'not detected'} is not accepted for {op.id}; "
                               f"required: {', '.join(op.allowed_modes)}.",
                {"observed_mode": observed or "not detected", "allowed_modes": op.allowed_modes},
            )
            if not allowed:
                blockers.append(f"Device mode is not valid for {op.id}.")
        if observed is None:
            blockers.extend(snippet(item) for item in (device_errors or [])[:5])

        masked = mask_identifier(serial)
        session_masked = ((session_data or {}).get("device") or {}).get("serial") or ""
        identity_ok = bool(session_masked) and session_masked == masked
        self._check(
            checks, "session_identity",
            "pass" if identity_ok else "blocked",
            "Phase 8 session identifier matches this device." if identity_ok
            else "Phase 8 session identifier does not match this device; run diagnostics for this serial.",
            {"session": session_masked, "observed": masked},
        )
        if not identity_ok:
            blockers.append("The diagnostic session is not bound to this device.")

        battery = _battery_percent(session_data)
        needs_firmware = any(op.requires_firmware for op, _ in operations)
        if battery is None:
            battery_status = "blocked" if needs_firmware else "warning"
            battery_detail = "Battery level is unavailable from the diagnostic session."
        else:
            battery_status = "pass" if battery >= MIN_BATTERY_PERCENT else "blocked"
            battery_detail = f"Battery level is {battery}%; minimum is {MIN_BATTERY_PERCENT}%."
        self._check(checks, "battery_level", battery_status, battery_detail, {"percent": battery})
        if battery_status == "blocked" and needs_firmware:
            blockers.append(battery_detail)
        elif battery_status == "warning":
            warnings.append(battery_detail)

        if any(op.id == "firmware.flash_partition" for op, _ in operations):
            self._bootloader_check(checks, blockers, warnings, serial, observed)

        context = device_context_from_session(session_data)
        firmware_snapshot = {}
        compatibility = {}
        if data.get("firmware_package_id"):
            self._firmware_checks(
                checks, blockers, warnings, data, operations, context, firmware_snapshot, compatibility
            )

        status = "blocked" if blockers else "pass"
        identity = {
            "device_serial_masked": masked,
            "session_device": session_masked,
            "context": {
                "manufacturer": context.manufacturer,
                "model": context.model,
                "codename": context.codename,
                "hardware_revision": context.hardware_revision,
                "android_version": context.android_version,
                "region": context.region,
            },
            "assertions": assertions,
        }
        digest_source = {
            "plan_id": plan_id,
            "actions": actions,
            "serial_digest": serial_digest,
            "checks": checks,
            "blockers": blockers,
        }
        digest = hashlib.sha256(
            json.dumps(digest_source, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
        ).hexdigest()
        return {
            "status": status,
            "checks": checks,
            "blockers": blockers,
            "warnings": warnings,
            "identity": identity,
            "compatibility": compatibility,
            "firmware_snapshot": firmware_snapshot,
            "digest": digest,
        }

    def _bootloader_check(self, checks, blockers, warnings, serial, observed):
        if str(observed or "").lower() not in {"fastboot", "bootloader"}:
            return
        try:
            result = self.command_gateway.read_fastboot_var(serial, "unlocked")
            value = str(result.get("value") or "").strip().lower()
            unlocked = value in {"yes", "true", "unlocked"}
            self._check(
                checks, "bootloader_unlock_state",
                "pass" if unlocked else "blocked",
                "Fastboot reports an unlocked bootloader; no lock bypass is attempted."
                if unlocked else f"Fastboot reported bootloader state '{value or 'unknown'}'; flashing is blocked.",
                {"evidence_ref": result.get("evidence_ref"), "value": snippet(value)},
            )
            if not unlocked:
                blockers.append("Bootloader is locked or its state is unknown; flashing is blocked.")
        except RepairOperationError as exc:
            self._check(checks, "bootloader_unlock_state", "blocked", str(exc), {})
            blockers.append(str(exc))

    def _firmware_checks(self, checks, blockers, warnings, plan_data, operations, context,
                         firmware_snapshot, compatibility):
        package_id = plan_data["firmware_package_id"]
        package = self.firmware.repository.get(package_id) if self.firmware else None
        if not package:
            self._check(checks, "firmware_record", "blocked", "Repository package was not found.", {})
            blockers.append("Firmware package was not found.")
            return
        path = Path(package.get("file_path") or "")
        contents = self._load_json(package.get("contents_json"), [])
        partitions = self._load_json(package.get("partitions_json"), [])
        firmware_snapshot.update({
            "id": package_id,
            "filename": path.name,
            "format": package.get("package_format"),
            "sha256": package.get("sha256"),
            "archive_status": package.get("archive_status"),
            "signature_status": package.get("signature_status"),
            "source_classification": package.get("source_classification"),
            "file_size": package.get("file_size"),
            "partitions": [Path(str(item)).name for item in partitions],
        })
        self._check(
            checks, "firmware_record", "pass",
            f"Repository package {package_id} was resolved to {path.name}.",
            {"package_id": package_id, "filename": path.name},
        )
        package_format = str(package.get("package_format") or "").upper()
        for op, _action in operations:
            if not op.requires_firmware or not op.allowed_formats:
                continue
            format_ok = package_format in op.allowed_formats
            self._check(
                checks, f"firmware_format.{op.id}",
                "pass" if format_ok else "blocked",
                f"Package format {package_format} is accepted for {op.id}." if format_ok
                else f"Package format {package_format} is not accepted for {op.id}.",
                {"package_format": package_format, "allowed": op.allowed_formats},
            )
            if not format_ok:
                blockers.append(f"Package format is not accepted for {op.id}.")

        if not path.is_file() or path.is_symlink():
            self._check(checks, "firmware_file", "blocked", "Firmware file is missing or is a symbolic link.", {})
            blockers.append("Firmware file is unavailable for validation.")
            return
        try:
            sha256, _md5, size = FirmwareIntegrityEngine().compute_hashes(path)
        except OSError as exc:
            self._check(checks, "firmware_file", "blocked", f"Firmware file could not be read: {exc}", {})
            blockers.append("Firmware file could not be read.")
            return
        stored_hash = str(package.get("sha256") or "").lower()
        hash_ok = bool(stored_hash) and sha256.lower() == stored_hash and size == package.get("file_size")
        self._check(
            checks, "firmware_hash", "pass" if hash_ok else "blocked",
            "Recalculated SHA-256 and size match the repository snapshot."
            if hash_ok else "Recalculated SHA-256 or size does not match the repository snapshot.",
            {"sha256": sha256, "repository_sha256": stored_hash, "size": size},
        )
        if not hash_ok:
            blockers.append("Firmware bytes changed after import; execution is blocked.")
            return

        classification = str(package.get("source_classification") or "").lower()
        classification_ok = classification in ALLOWED_SOURCE_CLASSIFICATIONS
        self._check(
            checks, "firmware_trust", "pass" if classification_ok else "blocked",
            f"Source classification is {classification}." if classification_ok
            else f"Source classification {classification or 'unknown'} is not trusted for repair.",
            {"classification": classification},
        )
        if not classification_ok:
            blockers.append("Firmware source classification is not trusted for repair.")

        archive_status = str(package.get("archive_status") or "").lower()
        archive_ok = archive_status == ArchiveStatus.VALID.value
        self._check(
            checks, "firmware_archive", "pass" if archive_ok else "blocked",
            f"Archive status is {archive_status}."
            if archive_ok else f"Archive status is {archive_status or 'not checked'}; execution is blocked.",
            {"archive_status": archive_status},
        )
        if not archive_ok:
            blockers.append("Firmware archive is not validated as usable.")

        signature_status = str(package.get("signature_status") or "").lower()
        if signature_status == SignatureStatus.FAILED.value:
            self._check(checks, "firmware_signature", "blocked", "Signature verification previously failed.", {})
            blockers.append("Firmware signature previously failed verification.")
        else:
            self._check(
                checks, "firmware_signature",
                "pass" if signature_status == SignatureStatus.VERIFIED.value else "warning",
                "Cryptographic signature was verified." if signature_status == SignatureStatus.VERIFIED.value
                else "Cryptographic signature verification is unavailable; hash is integrity only.",
                {"signature_status": signature_status},
            )
            if signature_status != SignatureStatus.VERIFIED.value:
                warnings.append("Authenticity is not proven; only repository integrity was checked.")

        try:
            assessment = self.firmware.compatibility.compare(context, package)
            assessment_data = assessment.to_dict()
            compatibility.update(assessment_data)
            status = str(getattr(assessment.status, "value", assessment.status))
            identity_ok = self._assessment_identity_ok(assessment)
            accepted = identity_ok and status in {
                CompatibilityStatus.COMPATIBLE.value,
                CompatibilityStatus.POSSIBLY_COMPATIBLE.value,
            }
            self._check(
                checks, "firmware_compatibility",
                "pass" if accepted else "blocked",
                f"Compatibility status {status}." if accepted
                else f"Compatibility status {status} is not accepted for execution.",
                {"status": status, "critical_missing": assessment_data.get("critical_missing") or [],
                 "identity_match": identity_ok},
            )
            if not accepted:
                blockers.append("Firmware is incompatible or identity evidence is insufficient.")
            if status == CompatibilityStatus.POSSIBLY_COMPATIBLE.value:
                warnings.append("Compatibility is possible but requires technician review of advisory warnings.")
        except Exception as exc:  # noqa: BLE001 - compatibility failure is a hard block
            self._check(checks, "firmware_compatibility", "blocked", f"Compatibility check failed: {exc}", {})
            blockers.append("Firmware compatibility could not be established.")

        for op, action in operations:
            if not op.requires_partition:
                continue
            partition = str(action.get("partition") or "").lower()
            evidence_names = {
                Path(str(item)).name.lower() for item in [*partitions, *contents]
            }
            found = partition in evidence_names or f"{partition}.img" in evidence_names
            self._check(
                checks, f"partition_evidence.{op.id}",
                "pass" if found else "blocked",
                f"Partition {partition} is evidenced in the package." if found
                else f"Partition {partition} is not evidenced in the package.",
                {"partition": partition, "evidence_count": len(evidence_names)},
            )
            if not found:
                blockers.append(f"Partition {partition} is not evidenced in the firmware package.")

    @staticmethod
    def _load_json(value, default):
        if not value:
            return default
        try:
            parsed = json.loads(value)
            return parsed if isinstance(parsed, list) else default
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _assessment_identity_ok(assessment):
        evidence = assessment.evidence or {}
        pairs = (
            ("device_manufacturer", "firmware_manufacturer"),
            ("device_model", "firmware_model"),
            ("device_codename", "firmware_codename"),
            ("device_hardware", "firmware_hardware"),
            ("device_region", "firmware_region"),
        )
        for device_key, firmware_key in pairs:
            device_value = evidence.get(device_key)
            firmware_value = evidence.get(firmware_key)
            if not device_value or not firmware_value:
                continue
            if str(firmware_value).upper() in MULTI_REGION:
                continue
            if _norm(device_value) != _norm(firmware_value):
                return False
        return True


__all__ = ["MIN_BATTERY_PERCENT", "REQUIRED_ASSERTIONS", "PreflightValidator", "device_context_from_session"]
