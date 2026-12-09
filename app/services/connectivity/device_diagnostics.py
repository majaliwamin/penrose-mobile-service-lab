"""Read-only, allowlisted Android device health snapshots over an authorised ADB link.

This service deliberately exposes typed diagnostic sections instead of an
arbitrary shell endpoint. It never pairs, connects, installs, changes settings,
or modifies device data.
"""
from __future__ import annotations

import hashlib
import re
import subprocess
import time

from app.engines.android_diagnostics.engine import is_valid_serial

from .device_identity import classify_android_properties


class DeviceDiagnosticsError(RuntimeError):
    """Raised when a safe device diagnostic cannot be completed."""


_PROPERTY_KEYS = {
    "manufacturer": "ro.product.manufacturer",
    "model": "ro.product.model",
    "device": "ro.product.device",
    "product": "ro.build.product",
    "android_release": "ro.build.version.release",
    "sdk": "ro.build.version.sdk",
    "build_id": "ro.build.id",
    "security_patch": "ro.build.version.security_patch",
    "brand": "ro.product.brand",
    "board_platform": "ro.board.platform",
    "soc": "ro.soc.model",
    "hardware": "ro.hardware",
    "cpu_abi": "ro.product.cpu.abi",
}
_ALLOWED_SECTIONS = {"device_info", "battery", "storage"}
_MAX_OUTPUT = 16_384


class AndroidDeviceDiagnostics:
    """Collect bounded, read-only health evidence from one authorised device."""

    def __init__(self, connectivity, *, run=subprocess.run, monotonic=time.monotonic):
        self.connectivity = connectivity
        self._run = run
        self._monotonic = monotonic

    @staticmethod
    def _mask_target(value):
        text = str(value or "").strip()
        digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:8]
        suffix = text[-4:] if text else ""
        return f"***{suffix} (id:{digest})" if text else ""

    def _adb_path(self):
        configured = self.connectivity.config.tool_paths().get("adb")
        runner = self.connectivity._raw_runner(self.connectivity.usb)
        located = runner.locate("adb") if runner is not None else None
        adb = configured or located
        if not adb:
            raise DeviceDiagnosticsError(
                "ADB is unavailable. Configure adb.exe or add Android platform-tools to PATH."
            )
        return str(adb)

    def _execute(self, adb, serial, *args):
        command = [adb, "-s", serial, *args]
        try:
            result = self._run(
                command, capture_output=True, text=True, timeout=12, check=False
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeviceDiagnosticsError(
                "ADB did not complete the diagnostic command. Refresh connectivity and retry."
            ) from exc
        if result.returncode != 0:
            raise DeviceDiagnosticsError(
                "The device rejected or could not complete a read-only ADB query. "
                "Refresh connectivity and check the phone is unlocked."
            )
        return (result.stdout or "")[:_MAX_OUTPUT]

    def _require_authorised(self, adb, serial):
        try:
            result = self._run(
                [adb, "devices", "-l"],
                capture_output=True, text=True, timeout=10, check=False,
            )
        except (OSError, subprocess.TimeoutExpired) as exc:
            raise DeviceDiagnosticsError("Could not refresh the ADB device list.") from exc
        if result.returncode != 0:
            raise DeviceDiagnosticsError("ADB device discovery failed; no diagnostic was run.")
        states = {}
        for line in (result.stdout or "").splitlines()[1:]:
            fields = line.split()
            if len(fields) >= 2:
                states[fields[0]] = fields[1]
        state = states.get(serial)
        if state != "device":
            explanation = {
                "unauthorized": "Unlock the phone and approve this computer's ADB authorisation prompt.",
                "offline": "The ADB endpoint is offline. Refresh the phone's Wireless debugging connection.",
                None: "The selected endpoint is no longer listed by ADB. Refresh devices.",
            }.get(state, "The selected endpoint is not authorised for ADB diagnostics.")
            raise DeviceDiagnosticsError(explanation)

    @staticmethod
    def _parse_battery(output):
        values = {}
        for line in output.splitlines():
            match = re.match(r"\s*(level|scale|status|health|plugged|voltage|temperature):\s*(-?\d+)", line)
            if match:
                values[match.group(1)] = int(match.group(2))
        level = values.get("level")
        scale = values.get("scale", 100)
        percentage = round(level * 100 / scale) if level is not None and scale else None
        status_labels = {
            1: "unknown", 2: "charging", 3: "discharging",
            4: "not_charging", 5: "full",
        }
        health_labels = {
            1: "unknown", 2: "good", 3: "overheat", 4: "dead",
            5: "over_voltage", 6: "unspecified_failure", 7: "cold",
        }
        return {
            "level_percent": percentage,
            "status": status_labels.get(values.get("status"), "unavailable"),
            "health": health_labels.get(values.get("health"), "unavailable"),
            "plugged": values.get("plugged"),
            "voltage_mv": values.get("voltage"),
            "temperature_tenths_c": values.get("temperature"),
            "evidence": "adb shell dumpsys battery",
        }

    @staticmethod
    def _parse_storage(output):
        lines = [line.split() for line in output.splitlines() if line.strip()]
        if len(lines) < 2:
            return {"status": "unavailable", "detail": "Android did not return a usable /data filesystem row."}
        row = lines[-1]
        if len(row) < 5:
            return {"status": "unavailable", "detail": "Android returned an incomplete filesystem row."}
        try:
            total_kb, used_kb, available_kb = (int(row[index]) for index in (1, 2, 3))
        except (ValueError, IndexError):
            return {"status": "unavailable", "detail": "Android returned non-numeric filesystem values."}
        return {
            "mount": "/data",
            "total_bytes": total_kb * 1024,
            "used_bytes": used_kb * 1024,
            "available_bytes": available_kb * 1024,
            "used_percent": round(used_kb * 100 / total_kb, 1) if total_kb else None,
            "filesystem": row[0],
            "evidence": "adb shell df -k /data",
        }

    def collect(self, serial, *, sections=None, identity=None):
        """Collect selected allowlisted sections from a currently authorised device."""
        if not is_valid_serial(serial):
            raise DeviceDiagnosticsError("Select a valid ADB device endpoint.")
        target = serial
        if sections is None:
            selected = set(_ALLOWED_SECTIONS)
        elif isinstance(sections, (list, tuple, set)) and all(
            isinstance(item, str) for item in sections
        ):
            selected = set(sections)
        else:
            raise DeviceDiagnosticsError("sections must be a list of named diagnostic sections.")
        if not selected or not selected.issubset(_ALLOWED_SECTIONS):
            raise DeviceDiagnosticsError("Only device_info, battery and storage diagnostics are supported.")
        self.connectivity._require(identity, "discovery")
        masked_target = self._mask_target(target)
        self.connectivity._throttled(identity, "device_diagnostics", masked_target)
        adb = self._adb_path()
        try:
            self._require_authorised(adb, target)
        except DeviceDiagnosticsError:
            self.connectivity._record(
                "device_diagnostics", identity, "blocked",
                target_id=masked_target, reason="adb_not_authorised",
                read_only=True,
            )
            raise
        started = self._monotonic()
        report = {
            "target": masked_target,
            "transport": "adb",
            "read_only": True,
            "generated_at_epoch": int(time.time()),
            "sections": {},
            "limitations": [
                "Battery health is the Android-reported status, not a laboratory capacity test.",
                "Storage reports the /data filesystem only.",
                "No sensor, camera, microphone, speaker or physical-button test is performed by this snapshot.",
            ],
        }
        if "device_info" in selected:
            props = {}
            for name, prop in _PROPERTY_KEYS.items():
                value = self._execute(adb, target, "shell", "getprop", prop).strip()
                props[name] = value[:160] or None
            props["identification"] = classify_android_properties(props)
            report["sections"]["device_info"] = props
        if "battery" in selected:
            output = self._execute(adb, target, "shell", "dumpsys", "battery")
            report["sections"]["battery"] = self._parse_battery(output)
        if "storage" in selected:
            output = self._execute(adb, target, "shell", "df", "-k", "/data")
            report["sections"]["storage"] = self._parse_storage(output)
        report["duration_ms"] = max(0, round((self._monotonic() - started) * 1000))
        self.connectivity._record(
            "device_diagnostics", identity, "completed",
            target_id=report["target"],
            sections=sorted(selected),
            read_only=True,
        )
        return report
