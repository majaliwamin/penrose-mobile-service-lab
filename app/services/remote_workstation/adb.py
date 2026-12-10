"""Typed ADB transport for the Phase 24 remote workstation.

Every device command is an argument vector. The module never builds a shell
string from device data, never uses ``shell=True`` and never interpolates raw
text into a command. Text entry is base64-encoded on the host and decoded on
the device inside a quoted command substitution whose alphabet is validated.

The runner is injectable so automated tests can simulate ADB without a phone.
"""

from __future__ import annotations

import base64
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from app.services.connectivity.usb import parse_adb_devices_l
from app.services.diagnostics.redaction import mask_identifier

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
SAFE_TEXT = re.compile(r"^[\x20-\x7e]{1,200}$")
ROTATION_VALUES = {0, 1, 2, 3}
BATTERY_STATES = {
    1: "unknown",
    2: "charging",
    3: "discharging",
    4: "not_charging",
    5: "full",
}


class ADBError(RuntimeError):
    """ADB is unavailable or returned an unusable response."""


class ADBUnavailable(ADBError):
    """The ADB executable cannot be started in this process."""


class ADBCommandError(ADBError):
    """A device command failed and its safe summary is reported."""

    def __init__(self, action, detail, *, returncode=None):
        self.action = action
        self.detail = str(detail or "")[:240]
        self.returncode = returncode
        suffix = f" (exit {returncode})" if returncode is not None else ""
        super().__init__(f"{action} failed: {self.detail}{suffix}")


@dataclass
class CommandResult:
    argv: list[str]
    returncode: int
    stdout: bytes = b""
    stderr: bytes = b""
    timed_out: bool = False

    @property
    def ok(self) -> bool:
        return self.returncode == 0 and not self.timed_out

    def text(self) -> str:
        raw = self.stdout or b""
        try:
            return raw.decode("utf-8", "replace")
        except (UnicodeDecodeError, AttributeError):
            return ""


@dataclass
class DeviceSummary:
    serial: str
    state: str
    transport: str
    properties: dict = field(default_factory=dict)
    connection: str = "adb"
    pairing: str = "connected"

    @property
    def serial_masked(self) -> str:
        return mask_identifier(self.serial)

    @property
    def model(self) -> str:
        return str(self.properties.get("model") or "")

    def public(self) -> dict:
        return {
            "serial_masked": self.serial_masked,
            "state": self.state,
            "transport": self.transport,
            "connection": self.connection,
            "pairing": self.pairing,
            "model": self.model,
        }


def _default_runner(argv, timeout, binary):
    try:
        completed = subprocess.run(
            argv,
            capture_output=True,
            timeout=timeout,
            shell=False,
            check=False,
        )
    except FileNotFoundError as exc:
        raise ADBUnavailable("ADB executable was not found") from exc
    except subprocess.TimeoutExpired as exc:
        return CommandResult(
            argv=list(argv),
            returncode=-1,
            stdout=exc.stdout or b"",
            stderr=(exc.stderr or b"") + b"\ncommand timed out",
            timed_out=True,
        )
    except OSError as exc:
        raise ADBUnavailable(f"ADB could not be started: {type(exc).__name__}") from exc
    return CommandResult(
        argv=list(argv),
        returncode=int(completed.returncode),
        stdout=completed.stdout or b"",
        stderr=completed.stderr or b"",
    )


class ADBClient:
    def __init__(self, executable=None, *, runner=None, timeout=15):
        self.executable = executable or "adb"
        self.runner = runner or _default_runner
        self.timeout = timeout

    # ------------------------------------------------------------- primitives
    def resolve(self) -> str:
        found = shutil.which(self.executable)
        return found or self.executable

    def run(self, serial, *args, timeout=None, binary=False) -> CommandResult:
        argv = [self.resolve()]
        if serial:
            argv += ["-s", str(serial)]
        argv += [str(arg) for arg in args]
        return self.runner(argv, timeout or self.timeout, binary)

    def shell(self, serial, *args, timeout=None) -> CommandResult:
        return self.run(serial, "shell", *args, timeout=timeout)

    def shell_text(self, serial, *args, timeout=None) -> str:
        result = self.shell(serial, *args, timeout=timeout)
        if not result.ok:
            detail = (result.stderr or result.stdout).decode("utf-8", "replace")
            raise ADBCommandError(
                f"adb shell {' '.join(str(a) for a in args[:2])}",
                detail.strip() or "no output",
                returncode=result.returncode,
            )
        return result.text()

    # ------------------------------------------------------------- discovery
    def devices(self) -> list[DeviceSummary]:
        result = self.run(None, "devices", "-l")
        if not result.ok:
            detail = result.stderr.decode("utf-8", "replace").strip()
            raise ADBUnavailable(detail[:200] or "adb devices failed")
        summaries = []
        for item in parse_adb_devices_l(result.text()):
            serial = item["serial"]
            wireless = (
                ":" in serial
                or "_adb-tls" in serial
                or item["properties"].get("transport_id", "").startswith("wifi")
            )
            summaries.append(DeviceSummary(
                serial=serial,
                state=item["state"],
                transport="wifi_adb" if wireless else "usb_adb",
                properties=dict(item["properties"]),
                connection="wireless" if wireless else "usb",
                pairing="connected",
            ))
        return summaries

    def mdns_services(self) -> list[dict]:
        result = self.run(None, "mdns", "services")
        if not result.ok:
            return []
        services = []
        for raw in result.text().splitlines():
            line = raw.strip()
            if not line or line.lower().startswith("list of discovered"):
                continue
            parts = line.split("\t")
            if len(parts) < 3:
                continue
            services.append({
                "name": parts[0].strip(),
                "type": parts[1].strip(),
                "endpoint": parts[2].strip(),
            })
        return services

    def pairing_state(self, serial) -> str:
        """Distinguish a paired-but-not-connected wireless device."""
        services = self.mdns_services()
        if not services:
            return "connected" if ":" in str(serial) else "not_applicable"
        name = str(serial).split(".")[0].split("-")[0]
        pairing = [
            item for item in services
            if "_adb-tls-pairing._tcp" in item["type"]
            and (name in item["name"] or item["name"] in str(serial))
        ]
        connected = [
            item for item in services
            if "_adb-tls-connect._tcp" in item["type"]
        ]
        if pairing and not connected:
            return "paired_not_connected"
        return "connected"

    # --------------------------------------------------------------- identity
    def props(self, serial) -> dict:
        text = self.shell_text(serial, "getprop")
        values = {}
        for line in text.splitlines():
            match = re.match(r"^\[([^\]]+)\]:\s*\[(.*)\]$", line.strip())
            if match:
                values[match.group(1)] = match.group(2)
        return values

    def battery(self, serial) -> dict:
        text = self.shell_text(serial, "dumpsys", "battery")
        level = re.search(r"level:\s*(\d+)", text)
        status = re.search(r"status:\s*(\d+)", text)
        powered = "AC powered: true" in text or "USB powered: true" in text
        return {
            "level": int(level.group(1)) if level else None,
            "status": BATTERY_STATES.get(
                int(status.group(1)) if status else 1, "unknown"
            ),
            "external_power": powered,
        }

    def display_size(self, serial) -> tuple[int, int]:
        text = self.shell_text(serial, "wm", "size")
        match = re.search(r"(\d+)x(\d+)", text)
        if not match:
            raise ADBCommandError("display size", "wm size returned no dimensions")
        return int(match.group(1)), int(match.group(2))

    def rotation(self, serial) -> int:
        text = self.shell_text(serial, "dumpsys", "display")
        match = re.search(r"mCurrentOrientation=(\d)", text)
        if not match:
            match = re.search(r"rotation\s+(\d)", text)
        return int(match.group(1)) if match else 0

    def identity(self, serial, summary=None) -> dict:
        summary = summary or self._find(serial)
        state = summary.state if summary else "disconnected"
        transport = summary.transport if summary else "unknown"
        details = {
            "serial_masked": mask_identifier(serial),
            "state": state,
            "transport": transport,
            "connection": summary.connection if summary else "unknown",
            "pairing": summary.pairing if summary else "unknown",
            "manufacturer": None,
            "model": None,
            "product": summary.properties.get("product") if summary else None,
            "android": None,
            "sdk": None,
            "abi": None,
            "battery": {"level": None, "status": "unknown", "external_power": False},
            "panel": {"width": None, "height": None},
            "rotation": None,
            "authorized": state == "authorized",
        }
        if state != "authorized":
            return details
        props = self.props(serial)
        details.update({
            "manufacturer": props.get("ro.product.manufacturer"),
            "model": props.get("ro.product.model"),
            "product": props.get("ro.product.device") or details["product"],
            "android": props.get("ro.build.version.release"),
            "sdk": props.get("ro.build.version.sdk"),
            "abi": props.get("ro.product.cpu.abi"),
            "fingerprint": props.get("ro.build.fingerprint"),
        })
        try:
            details["battery"] = self.battery(serial)
        except ADBError:
            pass
        try:
            width, height = self.display_size(serial)
            details["panel"] = {"width": width, "height": height}
            details["rotation"] = self.rotation(serial)
        except ADBError:
            pass
        return details

    def _find(self, serial):
        for item in self.devices():
            if item.serial == serial:
                return item
        return None

    # ---------------------------------------------------------------- tunnel
    def forward(self, serial, remote_socket, local_port=0) -> int:
        result = self.run(
            serial, "forward", f"tcp:{int(local_port)}", f"localabstract:{remote_socket}"
        )
        if not result.ok:
            raise ADBCommandError(
                "adb forward", result.stderr.decode("utf-8", "replace").strip()
            )
        text = result.text().strip()
        match = re.search(r"(\d+)", text)
        if not match:
            raise ADBCommandError("adb forward", "no local port was reported")
        return int(match.group(1))

    def remove_forward(self, serial, local_port):
        self.run(serial, "forward", "--remove", f"tcp:{int(local_port)}")

    # ----------------------------------------------------------------- agent
    def package_installed(self, serial, package) -> bool:
        result = self.shell(serial, "pm", "path", package)
        return result.ok and "package:" in result.text()

    def install(self, serial, apk_path) -> str:
        result = self.run(serial, "install", "-r", "-t", str(apk_path), timeout=180)
        text = (result.text() + result.stderr.decode("utf-8", "replace")).strip()
        if not result.ok or "Success" not in text:
            raise ADBCommandError("adb install", text[-240:] or "no output")
        return text[-240:]

    def start_activity(self, serial, component, extras=()) -> str:
        """Start an activity with typed ``--es``/``--ei`` extras."""
        args = ["am", "start", "-W", "-n", component]
        for flag, key, value in extras:
            if flag not in {"--es", "--ei", "--ez"}:
                raise ADBCommandError("am start", "unsupported extra type")
            if flag == "--ez":
                value = "true" if value else "false"
            args += [flag, str(key), str(value)]
        return self.shell_text(serial, *args, timeout=45)

    def force_stop(self, serial, package):
        self.shell(serial, "am", "force-stop", package)

    # ----------------------------------------------------------------- input
    def tap(self, serial, x, y):
        self.shell_text(serial, "input", "tap", str(int(x)), str(int(y)))

    def swipe(self, serial, x1, y1, x2, y2, duration_ms):
        self.shell_text(
            serial, "input", "swipe",
            str(int(x1)), str(int(y1)), str(int(x2)), str(int(y2)),
            str(int(duration_ms)),
        )

    def keyevent(self, serial, keycode):
        self.shell_text(serial, "input", "keyevent", str(keycode))

    def text(self, serial, value):
        """Type ASCII text using a base64-validated shell substitution.

        Android's ``input text`` only understands a limited alphabet. The
        caller validates the text; this method adds the final encoding guard so
        device data can never become shell syntax.
        """
        raw = str(value or "")
        if not SAFE_TEXT.match(raw):
            raise ADBCommandError(
                "text input",
                "only printable ASCII up to 200 characters is supported",
            )
        encoded = base64.b64encode(raw.encode("ascii")).decode("ascii")
        expression = f'"$(echo {encoded} | base64 -d)"'
        self.shell_text(serial, "input", "text", expression)

    def rotate(self, serial, rotation):
        if rotation not in ROTATION_VALUES:
            raise ADBCommandError("rotation", "rotation must be 0, 1, 2 or 3")
        self.shell_text(serial, "wm", "user-rotation", "lock", str(rotation))

    def rotation_settings(self, serial) -> dict:
        accelerometer = self.shell_text(
            serial, "settings", "get", "system", "accelerometer_rotation"
        ).strip()
        user_rotation = self.shell_text(
            serial, "settings", "get", "system", "user_rotation"
        ).strip()
        return {
            "accelerometer_rotation": accelerometer,
            "user_rotation": user_rotation,
        }

    def restore_rotation_settings(self, serial, settings):
        accelerometer = str(settings.get("accelerometer_rotation") or "").strip()
        rotation = str(settings.get("user_rotation") or "").strip()
        try:
            if rotation in {"0", "1", "2", "3"}:
                self.shell(serial, "settings", "put", "system", "user_rotation", rotation)
            if accelerometer in {"0", "1"}:
                self.shell(
                    serial, "settings", "put", "system",
                    "accelerometer_rotation", accelerometer,
                )
        except ADBError:
            pass

    # ------------------------------------------------------------ screenshot
    def screenshot(self, serial, *, max_bytes=16 * 1024 * 1024) -> bytes:
        result = self.run(serial, "exec-out", "screencap", "-p", binary=True)
        if not result.ok:
            raise ADBCommandError(
                "screencap", result.stderr.decode("utf-8", "replace").strip()
            )
        data = result.stdout or b""
        if not data.startswith(PNG_SIGNATURE):
            raise ADBCommandError("screencap", "output was not a PNG image")
        if len(data) > max_bytes:
            raise ADBCommandError("screencap", "PNG image exceeded the size limit")
        return data

    # ------------------------------------------------------------- recording
    def start_screenrecord(self, serial, remote_path, *, size, bitrate,
                           time_limit):
        argv = [
            self.resolve(), "-s", str(serial), "shell",
            "screenrecord", "--bit-rate", str(int(bitrate)),
            "--time-limit", str(int(time_limit)),
            "--size", str(size), str(remote_path),
        ]
        try:
            return subprocess.Popen(
                argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                shell=False,
            )
        except OSError as exc:
            raise ADBUnavailable(
                f"screenrecord could not be started: {type(exc).__name__}"
            ) from exc

    def stop_screenrecord(self, serial, remote_path):
        """Stop only the recorder writing ``remote_path``."""
        result = self.shell(serial, "pkill", "-INT", "-f", str(remote_path))
        return result.ok

    def pull(self, serial, remote_path, local_path):
        result = self.run(serial, "pull", str(remote_path), str(local_path))
        if not result.ok:
            raise ADBCommandError(
                "adb pull", result.stderr.decode("utf-8", "replace").strip()
            )
        return Path(local_path)

    def remove_file(self, serial, remote_path):
        self.shell(serial, "rm", "-f", str(remote_path))


def is_mp4(path):
    """Return True when the file starts with a valid ISO base-media ``ftyp``."""
    try:
        data = Path(path).read_bytes()[:16]
    except OSError:
        return False
    return len(data) >= 12 and data[4:8] == b"ftyp"


def png_size(data: bytes) -> tuple[int, int]:
    """Read width/height from a PNG IHDR chunk without external libraries."""
    if len(data) < 24 or not data.startswith(PNG_SIGNATURE):
        raise ADBCommandError("screencap", "PNG header is incomplete")
    width, height = struct.unpack(">II", data[16:24])
    return int(width), int(height)


__all__ = [
    "ADBClient",
    "ADBCommandError",
    "ADBError",
    "ADBUnavailable",
    "CommandResult",
    "DeviceSummary",
    "is_mp4",
    "png_size",
]
