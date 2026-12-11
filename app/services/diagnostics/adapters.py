"""Read-only device adapters with a strict command allowlist.

Nothing in this module can flash, reboot, unlock, erase, write to a partition,
install packages, record screens or send input to a device.
"""

import re
from dataclasses import dataclass

from app.engines.android_diagnostics.commands import CommandRunner
from app.engines.android_diagnostics.engine import (
    AndroidDiagnosticEngine,
    is_valid_serial,
)
from app.services.connectivity.validation import (
    ConnectivityValidationError,
    validate_endpoint,
    validate_port,
)

DESTRUCTIVE_TOKENS = {
    "reboot", "bootloader", "flash", "flashing", "erase", "format", "wipe",
    "factory-reset", "factory_reset", "unlock", "lock", "setprop", "put",
    "install", "uninstall", "push", "pull", "sync", "rm", "dd", "sh", "su",
    "am", "input", "screencap", "screenrecord", "recovery", "sideload",
}

SAFE_CAT_PATHS = {
    "/proc/cpuinfo", "/proc/meminfo", "/proc/stat", "/proc/mounts",
    "/sys/class/thermal/thermal_zone0/temp",
}

FASTBOOT_GETVARS = {
    "all", "product", "model", "board", "bootloader", "version-baseband",
    "version-bootloader", "max-download-size", "serialno", "hwrev",
}

ADB_SHELL_ALLOWLIST = {
    ("getprop",),
    ("dumpsys", "battery"),
    ("dumpsys", "batteryproperties"),
    ("dumpsys", "thermalservice"),
    ("dumpsys", "cpuinfo"),
    ("dumpsys", "meminfo"),
    ("dumpsys", "wifi"),
    ("dumpsys", "bluetooth_manager"),
    ("dumpsys", "telephony.registry"),
    ("dumpsys", "usb"),
    ("dumpsys", "sensorservice"),
    ("dumpsys", "diskstats"),
    ("dumpsys", "activity", "processes"),
    ("df", "-h", "/data"),
    ("cat", "/proc/cpuinfo"),
    ("cat", "/proc/meminfo"),
    ("cat", "/proc/stat"),
    ("cat", "/proc/mounts"),
    ("cat", "/sys/class/thermal/thermal_zone0/temp"),
    ("cmd", "wifi", "status"),
    ("ip", "route"),
    ("ip", "-f", "inet", "addr", "show", "wlan0"),
    ("pm", "list", "features"),
    ("wm", "size"),
    ("wm", "density"),
    ("settings", "get", "global", "airplane_mode_on"),
    ("settings", "get", "global", "bluetooth_on"),
    ("settings", "get", "system", "user_rotation"),
}


class ReadOnlyCommandError(ValueError):
    """Raised when a diagnostic module requests a non-allowlisted command."""


@dataclass
class CommandOutcome:
    returncode: int
    stdout: str
    stderr: str

    @property
    def ok(self):
        return self.returncode == 0


def validate_read_only(executable, args):
    """Validate an ADB/Fastboot invocation before any process is started."""
    executable = str(executable).lower()
    parts = [str(part) for part in args]
    if executable not in {"adb", "fastboot"}:
        raise ReadOnlyCommandError(f"executable is not allowlisted: {executable}")
    lowered = [part.lower() for part in parts]
    for token in lowered:
        if token in DESTRUCTIVE_TOKENS:
            raise ReadOnlyCommandError(f"destructive token rejected: {token}")
    if any(";" in part or "|" in part or "&" in part or "`" in part for part in parts):
        raise ReadOnlyCommandError("shell metacharacters are not permitted")
    if executable == "adb":
        if parts == ["devices", "-l"] or parts == ["devices"]:
            return tuple(parts)
        if "-s" not in parts or len(parts) < 4:
            raise ReadOnlyCommandError("ADB calls must target an explicit serial")
        serial_index = parts.index("-s") + 1
        if not is_valid_serial(parts[serial_index]):
            raise ReadOnlyCommandError("invalid ADB serial")
        if "shell" not in lowered:
            raise ReadOnlyCommandError("only adb shell read commands are supported")
        shell_index = lowered.index("shell") + 1
        shell_args = tuple(parts[shell_index:])
        if shell_args in ADB_SHELL_ALLOWLIST:
            return tuple(parts)
        if len(shell_args) == 4 and shell_args[:3] == ("logcat", "-d", "-t"):
            try:
                lines = int(shell_args[3])
            except ValueError as exc:
                raise ReadOnlyCommandError("invalid logcat line count") from exc
            if not 1 <= lines <= 300:
                raise ReadOnlyCommandError("logcat line count is outside 1..300")
            return tuple(parts)
        if len(shell_args) == 2 and shell_args[0] == "cat" and shell_args[1] in SAFE_CAT_PATHS:
            return tuple(parts)
        raise ReadOnlyCommandError(f"adb shell command is not allowlisted: {' '.join(shell_args)}")
    if parts == ["devices"]:
        return tuple(parts)
    if (len(parts) == 3 and parts[0] == "-s" and is_valid_serial(parts[1])
            and parts[2].startswith("getvar:") and parts[2][7:] in FASTBOOT_GETVARS):
        return tuple(parts)
    raise ReadOnlyCommandError(f"fastboot command is not allowlisted: {' '.join(parts)}")


def validate_connectivity_action(args):
    """Validate the narrow ADB action set used by the connectivity panel.

    This is deliberately separate from the read-only diagnostic allowlist. It
    accepts only explicit technician actions with validated endpoints/ports and
    never accepts a shell command, arbitrary serial or stdin secret here.
    """
    parts = [str(part) for part in args]
    lowered = [part.lower() for part in parts]
    if not parts:
        raise ReadOnlyCommandError("connectivity action is empty")

    def checked_endpoint(value):
        try:
            return validate_endpoint(value)
        except ConnectivityValidationError as exc:
            raise ReadOnlyCommandError(str(exc)) from exc

    def checked_port(value):
        try:
            return str(validate_port(value, minimum=1024))
        except ConnectivityValidationError as exc:
            raise ReadOnlyCommandError(str(exc)) from exc

    for token in lowered:
        if token in DESTRUCTIVE_TOKENS:
            raise ReadOnlyCommandError(f"destructive token rejected: {token}")
    if any(";" in part or "|" in part or "&" in part or "`" in part for part in parts):
        raise ReadOnlyCommandError("shell metacharacters are not permitted")

    if len(parts) == 2 and lowered[0] == "connect":
        return ("connect", checked_endpoint(parts[1]))
    if len(parts) in (1, 2) and lowered[0] == "disconnect":
        if len(parts) == 1:
            return ("disconnect",)
        return ("disconnect", checked_endpoint(parts[1]))
    if len(parts) == 2 and lowered[0] == "tcpip":
        return ("tcpip", checked_port(parts[1]))
    if len(parts) == 4 and parts[0] == "-s" and lowered[2] == "tcpip":
        if not is_valid_serial(parts[1]):
            raise ReadOnlyCommandError("invalid ADB serial")
        return ("-s", parts[1], "tcpip", checked_port(parts[3]))
    if len(parts) == 2 and lowered[0] == "pair":
        return ("pair", checked_endpoint(parts[1]))
    if parts == ["mdns", "services"]:
        return ("mdns", "services")
    raise ReadOnlyCommandError(f"connectivity action is not allowlisted: {' '.join(parts)}")


class SafeCommandRunner:
    """Wraps CommandRunner so every command passes through the allowlist."""

    def __init__(self, runner=None):
        self.runner = runner or CommandRunner()
        self.invocations: list[tuple[str, tuple[str, ...]]] = []

    def run(self, executable, args, timeout=None, input_text=None):
        try:
            validated = validate_read_only(executable, args)
        except ReadOnlyCommandError:
            if str(executable).lower() != "adb":
                raise
            validated = validate_connectivity_action(args)
        if input_text is not None:
            if str(executable).lower() != "adb" or len(validated) < 2 or validated[0].lower() != "pair":
                raise ReadOnlyCommandError("stdin input is only permitted for adb pair")
            if not re.fullmatch(r"\d{6}", str(input_text).strip()):
                raise ReadOnlyCommandError("invalid pairing code")
        self.invocations.append((str(executable), validated))
        options = {"timeout": timeout}
        if input_text is not None:
            options["input_text"] = input_text
        result = self.runner.run(executable, list(args), **options)
        return CommandOutcome(result.returncode, result.stdout, result.stderr)


class DeviceAdapter:
    """Common interface for read-only device adapters."""

    name = "base"
    runner: SafeCommandRunner

    def available(self):
        return bool(self.runner.runner.locate(self.name))

    def run(self, args, timeout=None):
        return self.runner.run(self.name, args, timeout=timeout)


class AdbAdapter(DeviceAdapter):
    name = "adb"

    def __init__(self, runner=None):
        self.runner = runner or SafeCommandRunner()

    def shell(self, serial, command, timeout=None):
        return self.run(["-s", serial, "shell", *command], timeout=timeout)


class FastbootAdapter(DeviceAdapter):
    name = "fastboot"

    def __init__(self, runner=None):
        self.runner = runner or SafeCommandRunner()

    def getvar(self, serial, name):
        return self.run(["-s", serial, "getvar:" + name])


class DeviceGateway:
    """Combines ADB/Fastboot enumeration with safe command execution."""

    def __init__(self, runner=None):
        self.safe_runner = runner or SafeCommandRunner()
        self.adb = AdbAdapter(self.safe_runner)
        self.fastboot = FastbootAdapter(self.safe_runner)
        self.engine = AndroidDiagnosticEngine(self.safe_runner.runner)

    def set_executable_paths(self, paths=None):
        """Apply explicit ADB/Fastboot paths from connectivity settings."""
        setter = getattr(self.safe_runner.runner, "set_executable_paths", None)
        if callable(setter):
            setter(paths)

    def enumerate(self):
        adb_devices, adb_errors = self.engine.list_adb_devices()
        fastboot_devices, fastboot_errors = self.engine.list_fastboot_devices()
        devices = []
        for serial, state in adb_devices:
            devices.append({"serial": serial, "mode": state, "interface": "adb"})
        for serial in fastboot_devices:
            if not any(item["serial"] == serial for item in devices):
                devices.append({"serial": serial, "mode": "fastboot", "interface": "fastboot"})
        return devices, adb_errors + fastboot_errors

    def capabilities(self):
        return {"adb": self.adb.available(), "fastboot": self.fastboot.available()}


__all__ = [
    "ADB_SHELL_ALLOWLIST",
    "DESTRUCTIVE_TOKENS",
    "FASTBOOT_GETVARS",
    "SAFE_CAT_PATHS",
    "AdbAdapter",
    "CommandOutcome",
    "DeviceAdapter",
    "DeviceGateway",
    "FastbootAdapter",
    "ReadOnlyCommandError",
    "SafeCommandRunner",
    "validate_connectivity_action",
    "validate_read_only",
]
