"""Advanced Android device identification with per-field provenance."""

import re

from app.engines.android_diagnostics.engine import (
    chipset_hint,
    parse_battery,
    parse_properties,
)

from .models import DeviceProfile, detected, inferred, unavailable, utc_now
from .redaction import mask_identifier

PROP_FIELDS = {
    "manufacturer": ("ro.product.manufacturer",),
    "model": ("ro.product.model",),
    "codename": ("ro.product.device", "ro.build.product", "ro.product.name"),
    "build_fingerprint": ("ro.build.fingerprint",),
    "android_version": ("ro.build.version.release",),
    "sdk_level": ("ro.build.version.sdk",),
    "security_patch_level": ("ro.build.version.security_patch",),
    "kernel_version": ("ro.kernel.version",),
    "baseband_version": ("ro.build.version.baseband", "gsm.version.baseband"),
    "boot_revision_hint": ("ro.boot.hardware.rev", "ro.boot.hardware.revision", "ro.boot.revision", "ro.hardware.rev"),
    "soc": ("ro.soc.model", "ro.board.platform"),
    "cpu_architecture": ("ro.product.cpu.abi",),
    "bootloader_state": ("ro.boot.bootloader", "ro.boot.verifiedbootstate"),
}

FASTBOOT_FIELDS = {
    "manufacturer": "product",
    "model": "model",
    "codename": "board",
    "boot_revision_hint": "hwrev",
    "baseband_version": "version-baseband",
    "bootloader_state": "version-bootloader",
}


def _put_property(fields, name, props, keys, source, confidence="high"):
    for key in keys:
        value = props.get(key)
        if value:
            fields[name] = detected(name, value, source, confidence, raw=f"{key}: {value}")
            return
    fields[name] = unavailable(name, source, f"None of {', '.join(keys)} was exposed by Android.")


def _add_facts(fields, source, facts, confidence="high"):
    for name, value in facts.items():
        if value not in (None, ""):
            fields[name] = detected(name, value, source, confidence)


def _mark_physical_board_revision_unavailable(fields, source):
    """Do not equate bootloader/firmware revision hints with PCB revision."""
    fields["hardware_revision"] = unavailable(
        "hardware_revision",
        source,
        "A physical motherboard revision has not been independently verified. "
        "Android boot properties and Fastboot hwrev are hints, not proof of the PCB revision.",
    )


def _mark_boot_revision_hint(fields, value, source, raw=None):
    if value:
        fields["boot_revision_hint"] = inferred(
            "boot_revision_hint",
            value,
            source,
            "Bootloader-provided revision hint; not verified as the physical motherboard PCB revision.",
            "low",
            raw=raw,
        )
    else:
        fields["boot_revision_hint"] = unavailable(
            "boot_revision_hint", source, "No boot revision hint was exposed."
        )


def _parse_cores(output):
    matches = re.findall(r"^processor\s*:\s*\d+", output or "", re.MULTILINE)
    return str(len(matches)) if matches else None


def _parse_meminfo(output, label):
    pattern = re.compile(rf"^{re.escape(label)}:\s*(\d+)\s*kB", re.MULTILINE)
    match = pattern.search(output or "")
    if not match:
        return None
    return f"{int(match.group(1)) // 1024} MiB"


def _parse_df_total(output):
    lines = (output or "").splitlines()
    if len(lines) < 2:
        return None
    columns = lines[1].split()
    return columns[1] if len(columns) >= 2 else None


def collect_device(gateway, serial, mode="adb", thresholds=None):
    """Collect identity information available for one connected device."""
    profile = DeviceProfile(serial=mask_identifier(serial), connection_mode=mode)
    profile.capabilities.update(gateway.capabilities())
    fields = profile.fields
    source = "adb_shell_getprop"
    props = {}

    if mode in {"device", "adb"}:
        props_result = gateway.adb.shell(serial, ["getprop"])
        if props_result.ok:
            props = parse_properties(props_result.stdout)
            for name, keys in PROP_FIELDS.items():
                _put_property(fields, name, props, keys, source)
            revision_value = next(
                (props.get(key) for key in PROP_FIELDS["boot_revision_hint"] if props.get(key)),
                None,
            )
            _mark_boot_revision_hint(
                fields, revision_value, source,
                raw=next((f"{key}: {props[key]}" for key in PROP_FIELDS["boot_revision_hint"]
                          if props.get(key)), None),
            )
            _mark_physical_board_revision_unavailable(fields, source)
            partition_values = {
                key: value for key, value in props.items()
                if key.startswith("ro.boot.") and ("partition" in key or "slot" in key)
            }
            if partition_values:
                fields["partition_layout"] = detected(
                    "partition_layout", partition_values, source, "medium", raw=partition_values
                )
            else:
                fields["partition_layout"] = unavailable(
                    "partition_layout", source, "Partition properties are not exposed by this build."
                )
            hint = chipset_hint(props)
            if hint:
                fields["chipset_family"] = inferred(
                    "chipset_family", hint, source,
                    "Derived conservatively from software properties; not a definitive silicon identifier.",
                    "low",
                )
            else:
                fields["chipset_family"] = unavailable(
                    "chipset_family", source, "No recognised chipset property was exposed."
                )
        else:
            reason = props_result.stderr.strip() or "ADB property read failed."
            for name in PROP_FIELDS:
                fields[name] = unavailable(name, source, reason, status="error")
            fields["hardware_revision"] = unavailable(
                "hardware_revision", source, "Physical PCB revision was not verified.", status="error"
            )
            fields["partition_layout"] = unavailable("partition_layout", source, reason, status="error")
            fields["chipset_family"] = unavailable("chipset_family", source, reason, status="error")

        cpu_result = gateway.adb.shell(serial, ["cat", "/proc/cpuinfo"])
        if cpu_result.ok:
            cores = _parse_cores(cpu_result.stdout)
            if cores:
                fields["cpu_cores"] = detected("cpu_cores", cores, "sysfs:/proc/cpuinfo")
            else:
                fields["cpu_cores"] = unavailable(
                    "cpu_cores", "sysfs:/proc/cpuinfo", "Processor entries were not exposed."
                )
        else:
            fields["cpu_cores"] = unavailable(
                "cpu_cores", "sysfs:/proc/cpuinfo", cpu_result.stderr.strip() or "Unavailable.", status="error"
            )

        memory_result = gateway.adb.shell(serial, ["cat", "/proc/meminfo"])
        if memory_result.ok:
            total = _parse_meminfo(memory_result.stdout, "MemTotal")
            if total:
                fields["ram"] = detected("ram", total, "sysfs:/proc/meminfo", "medium")
            else:
                fields["ram"] = unavailable("ram", "sysfs:/proc/meminfo", "MemTotal was not exposed.")
        else:
            fields["ram"] = unavailable(
                "ram", "sysfs:/proc/meminfo", memory_result.stderr.strip() or "Unavailable.", status="error"
            )

        storage_result = gateway.adb.shell(serial, ["df", "-h", "/data"])
        if storage_result.ok:
            total = _parse_df_total(storage_result.stdout)
            if total:
                fields["internal_storage"] = detected(
                    "internal_storage", total, "adb_shell_df", "medium"
                )
            else:
                fields["internal_storage"] = unavailable(
                    "internal_storage", "adb_shell_df", "df output was not parseable."
                )
        else:
            fields["internal_storage"] = unavailable(
                "internal_storage", "adb_shell_df",
                storage_result.stderr.strip() or "Unavailable.", status="error"
            )

        battery_result = gateway.adb.shell(serial, ["dumpsys", "battery"])
        if battery_result.ok:
            battery = parse_battery(battery_result.stdout)
            _add_facts(fields, "dumpsys_battery", {
                "battery_level": battery.get("level") + "%" if battery.get("level") else None,
                "battery_status": battery.get("status"),
                "battery_health": battery.get("health"),
            })
            for name in ("battery_level", "battery_status", "battery_health"):
                fields.setdefault(
                    name, unavailable(name, "dumpsys_battery", "Battery property was not exposed.")
                )
        else:
            for name in ("battery_level", "battery_status", "battery_health"):
                fields[name] = unavailable(
                    name, "dumpsys_battery", battery_result.stderr.strip() or "Unavailable.", status="error"
                )

        usb_result = gateway.adb.shell(serial, ["dumpsys", "usb"])
        if usb_result.ok and "connected" in usb_result.stdout.lower():
            fields["usb_connection"] = detected(
                "usb_connection", "connected (USB port state reported by Android)", "dumpsys_usb", "medium"
            )
        else:
            fields["usb_connection"] = unavailable(
                "usb_connection", "dumpsys_usb",
                usb_result.stderr.strip() or "USB state was not reported.",
                status="error" if not usb_result.ok else "unavailable",
            )
    elif mode in {"fastboot", "bootloader"}:
        for name, var_name in FASTBOOT_FIELDS.items():
            result = gateway.fastboot.getvar(serial, var_name)
            if result.ok:
                match = re.search(rf"^{re.escape(var_name)}:\s*(.+)$", result.stdout, re.MULTILINE)
                value = match.group(1).strip() if match else None
                if value and value.lower() not in {"unknown", ""}:
                    if name == "boot_revision_hint":
                        _mark_boot_revision_hint(fields, value, "fastboot_getvar", raw=result.stdout)
                    else:
                        fields[name] = detected(name, value, "fastboot_getvar", "high", raw=result.stdout)
                else:
                    fields[name] = unavailable(
                        name, "fastboot_getvar", f"getvar {var_name} returned no usable value."
                    )
            else:
                fields[name] = unavailable(
                    name, "fastboot_getvar", result.stderr.strip() or f"getvar {var_name} failed.", status="error"
                )
        _mark_physical_board_revision_unavailable(fields, "fastboot_getvar")
        fields["partition_layout"] = unavailable(
            "partition_layout", "fastboot_getvar",
            "Full partition layout was not collected in read-only fastboot mode.",
        )
        for name in ("kernel_version", "soc", "cpu_architecture", "cpu_cores", "ram",
                     "internal_storage", "battery_level", "battery_status", "battery_health",
                     "usb_connection", "chipset_family"):
            fields[name] = unavailable(name, "fastboot_getvar", "Property is not available in Fastboot mode.")
    else:
        for name in (*PROP_FIELDS, "hardware_revision", "partition_layout", "chipset_family", "cpu_cores", "ram",
                     "internal_storage", "battery_level", "battery_status", "battery_health", "usb_connection"):
            fields[name] = unavailable(
                name, "device_enumeration", f"Connection mode '{mode}' does not expose this field."
            )

    fields["adb_available"] = detected(
        "adb_available", profile.capabilities.get("adb", False), "local_capability_check"
    )
    fields["fastboot_available"] = detected(
        "fastboot_available", profile.capabilities.get("fastboot", False), "local_capability_check"
    )
    profile.fields["collected_at"] = detected("collected_at", utc_now(), "local_clock")
    return profile


def collect_all(gateway, thresholds=None):
    """Collect partial identity for every enumerated device."""
    devices, errors = gateway.enumerate()
    profiles = []
    for device in devices:
        if device["serial"] in {"????????", "0123456789ABCDEF"}:
            continue
        profiles.append(collect_device(gateway, device["serial"], device["mode"], thresholds))
    return profiles, errors


__all__ = ["PROP_FIELDS", "collect_all", "collect_device"]
