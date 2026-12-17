"""Screen mirroring and pointer/keyboard control for one ADB device.

Frames come from ``adb exec-out screencap -p``. Input events are forwarded
with ``adb shell input`` using an argument array and ``shell=False``. Every
action is permission checked, rate limited and audited. Typed text is never
written to the audit trail.
"""

from __future__ import annotations

import re
import subprocess
import time

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"

ACTION_PERMISSIONS = {
    "view": "diagnostics.view",
    "input": "diagnostics.run",
}

KEYCODES = {
    "back": "KEYCODE_BACK",
    "home": "KEYCODE_HOME",
    "recents": "KEYCODE_APP_SWITCH",
    "enter": "KEYCODE_ENTER",
    "delete": "KEYCODE_DEL",
    "tab": "KEYCODE_TAB",
    "menu": "KEYCODE_MENU",
    "power": "KEYCODE_POWER",
    "wakeup": "KEYCODE_WAKEUP",
    "sleep": "KEYCODE_SLEEP",
    "volume_up": "KEYCODE_VOLUME_UP",
    "volume_down": "KEYCODE_VOLUME_DOWN",
    "play_pause": "KEYCODE_MEDIA_PLAY_PAUSE",
    "up": "KEYCODE_DPAD_UP",
    "down": "KEYCODE_DPAD_DOWN",
    "left": "KEYCODE_DPAD_LEFT",
    "right": "KEYCODE_DPAD_RIGHT",
    "select": "KEYCODE_DPAD_CENTER",
    "notifications": "KEYCODE_NOTIFICATION",
}

# Characters that ``adb shell input text`` can carry without shell escaping.
SAFE_TEXT = re.compile(r"[A-Za-z0-9 .,!?@#_+/:-]")

MAX_TEXT_LENGTH = 120
ACTION_WINDOW_SECONDS = 10
MAX_ACTIONS_PER_WINDOW = 120
CONTROL_GRANT_TTL_SECONDS = 900


class MirrorUnavailable(RuntimeError):
    """Raised when ADB or the selected device cannot supply a screen frame."""


class MirrorRequestError(ValueError):
    """Raised when a mirroring request carries invalid values."""


class DeviceMirrorService:
    """One-frame-per-request mirroring with explicit input forwarding."""

    def __init__(self, connectivity):
        self.connectivity = connectivity
        self._actions: dict[tuple[str, str], list[float]] = {}
        self._control_grants: dict[tuple[str, str], float] = {}

    # ----------------------------------------------------------------- helpers
    def _adb(self):
        runner = self.connectivity._raw_runner(self.connectivity.usb)
        path = runner.locate("adb") if runner is not None else None
        if not path:
            raise MirrorUnavailable(
                "adb was not found. Install Android platform tools or set ADB_PATH."
            )
        return path

    def _identity(self, identity=None):
        return self.connectivity._identity(identity)

    def _record(self, action, identity, outcome, *, target="", **details):
        self.connectivity._record(
            f"mirror.{action}", identity, outcome,
            target_id=target, **details,
        )

    def _require(self, identity, action):
        permission = ACTION_PERMISSIONS[action]
        try:
            self.connectivity.rbac.require(self._identity(identity)["role"], permission)
        except PermissionError:
            self._record(
                action, identity, "blocked",
                reason="permission_denied", required_permission=permission,
            )
            raise

    def _serial(self, serial):
        value = str(serial or "").strip()
        if not value:
            raise MirrorRequestError("select a connected device first")
        # A serial is an ADB selector, never a shell fragment.
        if not re.fullmatch(r"[A-Za-z0-9._:-]{1,128}", value):
            raise MirrorRequestError("the device serial is not valid")
        return value

    def _throttle(self, identity, serial):
        now = time.monotonic()
        key = (self._identity(identity)["actor"], serial)
        recent = [stamp for stamp in self._actions.get(key, []) if now - stamp < ACTION_WINDOW_SECONDS]
        if len(recent) >= MAX_ACTIONS_PER_WINDOW:
            self._record(
                "input", identity, "blocked", target=serial,
                reason="rate_limit_exceeded", limit=MAX_ACTIONS_PER_WINDOW,
            )
            from .service import ConnectivityBlocked

            raise ConnectivityBlocked(
                "screen input is rate limited; wait a moment and try again"
            )
        recent.append(now)
        self._actions[key] = recent

    def control(self, identity, payload=None):
        """Grant or revoke a short-lived, explicit per-device input permission."""
        payload = payload if isinstance(payload, dict) else {}
        serial = self._serial(payload.get("serial"))
        enabled = payload.get("enabled")
        if not isinstance(enabled, bool):
            raise MirrorRequestError("enabled must be a boolean")
        actor = self._identity(identity)["actor"]
        key = (actor, serial)
        if enabled:
            if payload.get("consent") is not True:
                raise MirrorRequestError("explicit control consent is required")
            self._require(identity, "input")
            self._control_grants[key] = time.monotonic() + CONTROL_GRANT_TTL_SECONDS
            self._record(
                "control_enable", identity, "success", target=serial,
                consent=True, ttl_seconds=CONTROL_GRANT_TTL_SECONDS,
            )
            return {"control_enabled": True, "expires_in": CONTROL_GRANT_TTL_SECONDS,
                    "serial_masked": self._mask(serial)}
        self._control_grants.pop(key, None)
        self._record("control_disable", identity, "success", target=serial)
        return {"control_enabled": False, "serial_masked": self._mask(serial)}

    def _require_control_grant(self, identity, serial):
        key = (self._identity(identity)["actor"], serial)
        expiry = self._control_grants.get(key)
        if expiry is None or time.monotonic() >= expiry:
            self._control_grants.pop(key, None)
            self._record(
                "input", identity, "blocked", target=serial,
                reason="explicit_control_consent_required",
            )
            raise PermissionError(
                "touch, keyboard and text input are disabled until explicitly enabled for this device session"
            )

    def _run(self, serial, args, *, timeout=15, binary=False):
        command = [self._adb(), "-s", serial, *[str(arg) for arg in args]]
        options = {
            "capture_output": True,
            "timeout": timeout,
            "shell": False,
        }
        if not binary:
            options["text"] = True
            options["errors"] = "replace"
        try:
            return subprocess.run(command, check=False, **options)
        except subprocess.TimeoutExpired as exc:
            raise MirrorUnavailable("the device did not answer in time") from exc
        except OSError as exc:
            raise MirrorUnavailable(f"adb could not start: {exc}") from exc

    @staticmethod
    def _mask(serial):
        text = str(serial or "")
        if len(text) <= 2:
            return "**"
        return text[0] + "*" * (len(text) - 2) + text[-1]

    # ------------------------------------------------------------------- reads
    def devices(self):
        """Return the devices that ADB reports as authorised for shell access."""
        result = self._run_global(["devices", "-l"], "adb devices -l")
        rows = []
        for line in str(result.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) < 2:
                continue
            serial, state = parts[0], parts[1]
            if state != "device":
                continue
            model = ""
            for part in parts[2:]:
                if part.startswith("model:"):
                    model = part.split(":", 1)[1].replace("_", " ").strip()
            rows.append({
                "serial": serial,
                "serial_masked": self._mask(serial),
                "model": model or "Android device",
            })
        return rows

    def _run_global(self, args, label):
        command = [self._adb(), *[str(arg) for arg in args]]
        try:
            return subprocess.run(
                command, capture_output=True, text=True, errors="replace",
                timeout=20, shell=False, check=False,
            )
        except subprocess.TimeoutExpired as exc:
            raise MirrorUnavailable(f"{label} timed out") from exc
        except OSError as exc:
            raise MirrorUnavailable(f"adb could not start: {exc}") from exc

    def status(self, identity=None):
        self._require(identity, "view")
        available = True
        error = ""
        try:
            devices = self.devices()
        except MirrorUnavailable as exc:
            available = False
            error = str(exc)
            devices = []
        return {
            "service": "mirror",
            "available": available,
            "error": error,
            "devices": devices,
            "max_actions_per_window": MAX_ACTIONS_PER_WINDOW,
            "window_seconds": ACTION_WINDOW_SECONDS,
            "note": "Frames are captured on request. Input is forwarded only when you use this panel.",
        }

    def frame(self, serial, identity=None):
        """Return one PNG frame of the device screen."""
        self._require(identity, "view")
        serial = self._serial(serial)
        result = self._run(serial, ["exec-out", "screencap", "-p"], timeout=20, binary=True)
        data = result.stdout or b""
        if result.returncode != 0 or not data.startswith(PNG_SIGNATURE):
            self._record("frame", identity, "failed", target=serial, returncode=result.returncode)
            detail = str((result.stderr or b"").decode("utf-8", "replace")).strip()
            raise MirrorUnavailable(
                "the device did not return a screen image"
                + (f" ({detail[:120]})" if detail else "")
            )
        return data

    # ----------------------------------------------------------------- actions
    def input(self, identity, payload=None):
        """Forward one tap, swipe, key press or short text entry."""
        self._require(identity, "input")
        payload = payload if isinstance(payload, dict) else {}
        serial = self._serial(payload.get("serial"))
        self._require_control_grant(identity, serial)
        action = str(payload.get("action") or "").strip().lower()
        self._throttle(identity, serial)
        args = ["shell", "input"] + self._input_args(action, payload)
        result = self._run(serial, args, timeout=15)
        if result.returncode != 0:
            detail = str(result.stderr or "").strip()
            self._record(
                action or "unknown", identity, "failed",
                target=serial, returncode=result.returncode,
            )
            raise MirrorUnavailable(
                "the device rejected the input"
                + (f" ({detail[:120]})" if detail else "")
            )
        self._record(action, identity, "success", target=serial)
        return {"status": "ok", "action": action, "serial_masked": self._mask(serial)}

    def _input_args(self, action, payload):
        if action == "tap":
            x, y = self._point(payload, "x", "y")
            return ["tap", x, y]
        if action == "swipe":
            x1, y1 = self._point(payload, "x1", "y1")
            x2, y2 = self._point(payload, "x2", "y2")
            duration = self._number(payload.get("duration", 220), "duration", 40, 5000)
            return ["swipe", x1, y1, x2, y2, duration]
        if action == "longpress":
            x, y = self._point(payload, "x", "y")
            return ["swipe", x, y, x, y, 800]
        if action == "key":
            name = str(payload.get("key") or "").strip().lower()
            code = KEYCODES.get(name)
            if not code:
                raise MirrorRequestError(
                    "supported keys: " + ", ".join(sorted(KEYCODES))
                )
            return ["keyevent", code]
        if action == "text":
            text = str(payload.get("text") or "")
            if not text:
                raise MirrorRequestError("type some text first")
            if len(text) > MAX_TEXT_LENGTH:
                raise MirrorRequestError(f"text is limited to {MAX_TEXT_LENGTH} characters")
            if not all(SAFE_TEXT.fullmatch(char) for char in text):
                raise MirrorRequestError(
                    "text may contain only letters, digits, spaces and . , ! ? @ # _ + / : -"
                )
            return ["text", text.replace(" ", "%s")]
        raise MirrorRequestError("unknown input action")

    @staticmethod
    def _number(value, label, low, high):
        try:
            number = int(value)
        except (TypeError, ValueError) as exc:
            raise MirrorRequestError(f"{label} must be a whole number") from exc
        if number < low or number > high:
            raise MirrorRequestError(f"{label} must be between {low} and {high}")
        return number

    def _point(self, payload, x_key, y_key):
        x = self._number(payload.get(x_key), x_key, 0, 20000)
        y = self._number(payload.get(y_key), y_key, 0, 20000)
        return x, y


__all__ = [
    "KEYCODES",
    "DeviceMirrorService",
    "MirrorRequestError",
    "MirrorUnavailable",
]
