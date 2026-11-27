"""Named, operation-scoped repair actions.

This module is intentionally the only place that maps a repair operation name
to ADB/Fastboot arguments. API clients can never supply an executable or an
argument list; they can only choose a catalog operation by ID.
"""

import hashlib
import json
import os
from dataclasses import dataclass
from pathlib import Path

from app.engines.android_diagnostics.engine import is_valid_serial
from app.services.diagnostics.redaction import mask_identifier, redact_text, snippet

MODIFYING_ENV = "PENROSE_REPAIR_ALLOW_MODIFYING"
ALLOWED_SOURCE_CLASSIFICATIONS = frozenset({"official", "oem", "carrier"})
READ_FASTBOOT_VARS = frozenset({
    "unlocked", "product", "model", "board", "hwrev", "serialno", "max-download-size",
})
FLASH_PARTITION_ALLOWLIST = frozenset({
    "boot", "recovery", "vbmeta", "dtbo", "system", "vendor", "product", "super",
})


class RepairOperationError(ValueError):
    """Raised when an operation or its parameters are outside the catalog."""


class ModifyingActionsDisabled(RepairOperationError):
    """Raised when the explicit environment opt-in has not been provided."""


@dataclass(frozen=True)
class RepairOperation:
    id: str
    executable: str
    title: str
    risk: str
    allowed_modes: tuple[str, ...]
    requires_firmware: bool = False
    requires_partition: bool = False
    allowed_formats: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    timeout: int = 30
    rollback_id: str | None = None

    def build_args(self, serial, firmware_path=None, partition=None):
        """Build an exact argument array; never accept caller-supplied args."""
        if not is_valid_serial(serial):
            raise RepairOperationError("a valid device serial is required")
        if self.requires_firmware:
            if not firmware_path:
                raise RepairOperationError(f"{self.id} requires repository firmware")
            path = Path(firmware_path)
            if not path.is_file():
                raise RepairOperationError("firmware file is unavailable")
        if self.requires_partition and partition not in FLASH_PARTITION_ALLOWLIST:
            raise RepairOperationError("partition is not in the repair allowlist")
        if self.id == "firmware.sideload":
            return ("-s", serial, "sideload", str(Path(firmware_path)))
        if self.id == "firmware.flash_partition":
            return ("-s", serial, "flash", partition, str(Path(firmware_path)))
        if self.id == "device.reboot_recovery":
            return ("-s", serial, "reboot", "recovery")
        if self.id == "device.reboot_bootloader":
            return ("-s", serial, "reboot", "bootloader")
        if self.id == "device.fastboot_reboot":
            return ("-s", serial, "reboot")
        raise RepairOperationError(f"unsupported operation: {self.id}")


COMMON_WARNINGS = (
    "Only perform this workflow on a device you own or are authorised to service.",
    "This tool does not bypass bootloader locks, FRP, MDM, ownership checks or device protection.",
    "No automatic retry is performed; a failed step stops the workflow.",
)

OPERATIONS: dict[str, RepairOperation] = {
    op.id: op for op in (
        RepairOperation(
            id="device.reboot_recovery",
            executable="adb",
            title="Reboot into Android recovery",
            risk="low",
            allowed_modes=("adb", "device", "recovery"),
            warnings=(*COMMON_WARNINGS, "Rebooting interrupts any active device work."),
            timeout=20,
        ),
        RepairOperation(
            id="device.reboot_bootloader",
            executable="adb",
            title="Reboot into Fastboot/bootloader",
            risk="medium",
            allowed_modes=("adb", "device"),
            warnings=(*COMMON_WARNINGS, "Bootloader mode may expose partition writes; continue only when required."),
            timeout=20,
        ),
        RepairOperation(
            id="firmware.sideload",
            executable="adb",
            title="Sideload a verified OTA package",
            risk="high",
            allowed_modes=("recovery", "sideload"),
            requires_firmware=True,
            allowed_formats=("ZIP", "OTA"),
            warnings=(
                *COMMON_WARNINGS,
                "Sideloading an OTA can erase user data or fail if the package is for another build.",
                "The package must be identity-matched and hash-checked before execution.",
            ),
            timeout=180,
            rollback_id="device.reboot_recovery",
        ),
        RepairOperation(
            id="firmware.flash_partition",
            executable="fastboot",
            title="Flash one allowlisted partition image",
            risk="high",
            allowed_modes=("fastboot", "bootloader"),
            requires_firmware=True,
            requires_partition=True,
            allowed_formats=("IMG", "SPARSE_IMG", "PARTITION_IMAGE"),
            warnings=(
                *COMMON_WARNINGS,
                "Flashing a partition can permanently damage the device or void warranty.",
                "Flashing is blocked unless the bootloader already reports an unlocked state.",
                "Only an allowlisted partition from an identity-matched repository package may be written.",
            ),
            timeout=120,
            rollback_id="device.fastboot_reboot",
        ),
        RepairOperation(
            id="device.fastboot_reboot",
            executable="fastboot",
            title="Reboot out of Fastboot",
            risk="low",
            allowed_modes=("fastboot", "bootloader"),
            warnings=(*COMMON_WARNINGS, "This is a safe exit action; it does not restore written partitions."),
            timeout=20,
        ),
    )
}


def get_operation(operation_id):
    try:
        return OPERATIONS[str(operation_id)]
    except KeyError as exc:
        raise RepairOperationError(f"unknown repair operation: {operation_id}") from exc


def list_operations():
    return [
        {
            **{
                key: getattr(op, key)
                for key in (
                    "id", "executable", "title", "risk", "allowed_modes",
                    "requires_firmware", "requires_partition", "allowed_formats",
                    "warnings", "timeout", "rollback_id",
                )
            },
            "category": "modifying" if op.id.startswith(("firmware.", "device.reboot", "device.fastboot")) else "read",
        }
        for op in OPERATIONS.values()
    ]


def modifying_allowed(environ=None):
    value = (environ or os.environ).get(MODIFYING_ENV, "")
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def require_modifying_allowed(environ=None):
    if not modifying_allowed(environ):
        raise ModifyingActionsDisabled(
            f"modifying repair actions are disabled; set {MODIFYING_ENV}=1 after reviewing warnings"
        )


def confirmation_phrase(plan_id):
    return f"CONFIRM REPAIR {int(plan_id)}"


def command_evidence(executable, args, serial=None):
    """Return a redacted command snapshot and a digest of the exact arguments."""
    parts = [str(part) for part in args]
    exact = json.dumps([str(executable), *parts], ensure_ascii=False, sort_keys=True)
    redacted = []
    for part in parts:
        if serial and part == serial:
            redacted.append(mask_identifier(serial))
        elif "/" in part or "\\" in part or (len(part) > 2 and part[1] == ":"):
            redacted.append(Path(part).name)
        else:
            redacted.append(snippet(redact_text(part)))
    return {
        "executable": str(executable),
        "args": redacted,
        "digest": hashlib.sha256(exact.encode("utf-8")).hexdigest(),
    }


__all__ = [
    "ALLOWED_SOURCE_CLASSIFICATIONS",
    "FLASH_PARTITION_ALLOWLIST",
    "MODIFYING_ENV",
    "READ_FASTBOOT_VARS",
    "ModifyingActionsDisabled",
    "RepairOperation",
    "RepairOperationError",
    "command_evidence",
    "confirmation_phrase",
    "get_operation",
    "list_operations",
    "modifying_allowed",
    "require_modifying_allowed",
]
