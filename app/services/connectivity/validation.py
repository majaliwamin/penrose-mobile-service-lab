"""Validation and redaction helpers for device connectivity actions.

Every value that can reach an ADB command line is validated here before the
strict command allowlist in ``diagnostics.adapters`` accepts it. Pairing codes
are accepted only through this module and are never included in command
arguments, audit details, logs or persisted records.
"""

from __future__ import annotations

import hashlib
import ipaddress
import re

from app.engines.android_diagnostics.engine import is_valid_serial

_HOSTNAME = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?(?:\.[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?)*$")
_FORBIDDEN = re.compile(r"[\s;|&`<>$\"'\\()]")
_PAIR_CODE = re.compile(r"^\d{6}$")
_MAX_EXECUTABLE_PATH = 1024

TRANSPORTS = {
    "usb_adb", "usb_fastboot", "wifi_adb", "wifi_adb_paired",
    "mdns_adb", "bluetooth", "unknown",
}

CONNECTION_STATES = {
    "connected", "authorized", "unauthorized", "offline", "paired",
    "pairing_required", "discovered", "disconnected", "error", "unsupported",
    "recovery", "sideload",
}


class ConnectivityValidationError(ValueError):
    """Raised when an endpoint, port, serial or pairing code is invalid."""


def validate_endpoint(value):
    """Normalise and validate an ``host:port`` ADB endpoint."""
    text = str(value or "").strip()
    if not text or len(text) > 253 or _FORBIDDEN.search(text):
        raise ConnectivityValidationError("invalid endpoint")
    if ":" not in text:
        raise ConnectivityValidationError("endpoint must use host:port form")
    host, raw_port = text.rsplit(":", 1)
    if not host or not raw_port.isdigit():
        raise ConnectivityValidationError("endpoint must use host:port form")
    port = int(raw_port)
    if not 1 <= port <= 65535:
        raise ConnectivityValidationError("endpoint port is outside 1..65535")

    # IPv6 literals must be bracketed so the final colon is the ADB port separator.
    if host.startswith("[") and host.endswith("]"):
        literal = host[1:-1]
        try:
            address = ipaddress.ip_address(literal)
        except ValueError:
            raise ConnectivityValidationError("endpoint host is invalid") from None
        if address.version != 6:
            raise ConnectivityValidationError("brackets are reserved for IPv6 endpoints")
        host = f"[{address.compressed}]"
    else:
        if ":" in host:
            raise ConnectivityValidationError("IPv6 endpoints must use brackets")
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not _HOSTNAME.fullmatch(host):
                raise ConnectivityValidationError("endpoint host is invalid") from None
    return f"{host}:{port}"


def validate_port(value, *, minimum=1024):
    """Validate a technician-selected TCP port for ``adb tcpip``."""
    try:
        port = int(value)
    except (TypeError, ValueError) as exc:
        raise ConnectivityValidationError("port must be an integer") from exc
    if not minimum <= port <= 65535:
        raise ConnectivityValidationError(f"port must be between {minimum} and 65535")
    return port


def validate_serial(value):
    if not is_valid_serial(value):
        raise ConnectivityValidationError("invalid device serial")
    return str(value)


def validate_pairing_code(value):
    """Accept only the six-digit wireless debugging pairing code."""
    text = re.sub(r"[\s-]", "", str(value or ""))
    if not _PAIR_CODE.fullmatch(text):
        raise ConnectivityValidationError("pairing code must be six digits")
    return text


def validate_executable_path(value):
    """Validate a local ADB/Fastboot override without shell interpretation.

    Spaces and platform path separators are allowed. Control characters and
    oversized values are rejected; the path itself is reported by toolchain
    diagnostics and is never passed to a shell.
    """
    text = "" if value is None else str(value).strip()
    if len(text) > _MAX_EXECUTABLE_PATH:
        raise ConnectivityValidationError(
            f"executable path must be at most {_MAX_EXECUTABLE_PATH} characters"
        )
    if any(ord(char) < 32 or ord(char) == 127 for char in text):
        raise ConnectivityValidationError("executable path contains a control character")
    return text


def normalize_transport(value):
    transport = str(value or "unknown").strip().lower()
    if transport not in TRANSPORTS:
        return "unknown"
    return transport


def normalize_state(value):
    state = str(value or "disconnected").strip().lower().replace(" ", "_")
    if state == "no_permissions":
        return "unauthorized"
    if state in {"device", "adb"}:
        return "authorized"
    if state == "fastboot":
        return "connected"
    if state not in CONNECTION_STATES:
        return "error"
    return state


def stable_device_id(value):
    """Stable, non-reversible correlation id derived from a real identifier."""
    return hashlib.sha256(str(value or "").encode("utf-8")).hexdigest()[:16]


def mask_endpoint(value):
    """Display-safe endpoint; the port is retained for technician correlation."""
    text = str(value or "")
    if ":" not in text:
        return "[REDACTED]"
    host, port = text.rsplit(":", 1)
    return f"[REDACTED]:{port}" if host else "[REDACTED]"


def redact_mapping(values):
    """Recursively redact log-like metadata before persistence or display."""
    # Imported lazily to avoid a package import cycle when connectivity is the
    # first service imported in a process (for example the Phase 24 module).
    from app.services.diagnostics.redaction import redact_value

    return redact_value(values)


__all__ = [
    "CONNECTION_STATES",
    "TRANSPORTS",
    "ConnectivityValidationError",
    "mask_endpoint",
    "normalize_state",
    "normalize_transport",
    "redact_mapping",
    "stable_device_id",
    "validate_endpoint",
    "validate_executable_path",
    "validate_pairing_code",
    "validate_port",
    "validate_serial",
]
