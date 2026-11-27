"""Wi-Fi ADB, wireless debugging pairing and mDNS discovery.

All actions are technician-initiated. Pairing codes are supplied on stdin so
they never appear in process arguments, invocation logs, audit rows or reports.
"""

from __future__ import annotations

from app.services.diagnostics.adapters import SafeCommandRunner

from .models import DeviceEndpoint, TransportAssessment
from .validation import (
    ConnectivityValidationError,
    mask_endpoint,
    normalize_state,
    redact_mapping,
    validate_endpoint,
    validate_pairing_code,
    validate_port,
    validate_serial,
)

_PAIRING_SERVICE = "_adb-tls-pairing"
_CONNECT_SERVICE = "_adb-tls-connect"
_PAIRING_ALIASES = (_PAIRING_SERVICE, _PAIRING_SERVICE.lstrip("_"))
_CONNECT_ALIASES = (_CONNECT_SERVICE, _CONNECT_SERVICE.lstrip("_"))


def parse_mdns_services(output):
    """Parse ``adb mdns services`` into conservative, non-connected endpoints."""
    results = []
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of"):
            continue
        lowered = line.lower()
        pairing = any(alias in lowered for alias in _PAIRING_ALIASES)
        connecting = any(alias in lowered for alias in _CONNECT_ALIASES)
        if not pairing and not connecting and "_adb" not in lowered:
            continue
        tokens = line.split()
        if len(tokens) < 3:
            continue
        port = tokens[-1]
        host = tokens[-2]
        try:
            endpoint = validate_endpoint(f"{host}:{port}")
        except ConnectivityValidationError:
            continue
        pairing = pairing and not connecting
        results.append(DeviceEndpoint(
            serial=endpoint,
            transport="mdns_adb",
            connection_state="pairing_required" if pairing else "offline",
            endpoint=endpoint,
            discovery_source="adb mdns services",
            display_name=(_PAIRING_SERVICE if pairing else _CONNECT_SERVICE),
            properties={"service": tokens[0], "endpoint_masked": mask_endpoint(endpoint)},
            capabilities={"adb_shell": False, "fastboot": False,
                          "diagnostics": False, "pair": pairing, "connect": not pairing},
            notes=[
                "mDNS advertises a service only; reachability is not confirmed.",
                "Pair or connect explicitly from this panel. No automatic connection is attempted.",
            ],
            limitations=[
                "Client isolation, guest Wi-Fi, MiFi routing and local firewall rules may block this endpoint.",
            ],
            provenance="tool_observed",
            confidence="medium",
        ))
    return results


class WiFiADBTransport:
    def __init__(self, runner=None):
        self.runner = runner or SafeCommandRunner()

    def _redact(self, result, secret):
        def clean(value):
            text = str(value or "")
            return text.replace(secret, "[REDACTED]") if secret else text

        return type(result)(result.returncode, clean(result.stdout), clean(result.stderr))

    def connect(self, endpoint, timeout=12):
        endpoint = validate_endpoint(endpoint)
        result = self.runner.run("adb", ["connect", endpoint], timeout=timeout)
        text = f"{result.stdout} {result.stderr}".lower()
        ok = result.ok and ("connected to" in text or "already connected" in text)
        return {
            "success": ok,
            "endpoint": endpoint,
            "endpoint_masked": mask_endpoint(endpoint),
            "returncode": result.returncode,
            "detail": (result.stdout or result.stderr or "").strip()[:240],
        }

    def disconnect(self, endpoint=None, timeout=12):
        args = ["disconnect"]
        if endpoint:
            args.append(validate_endpoint(endpoint))
        result = self.runner.run("adb", args, timeout=timeout)
        return {
            "success": result.ok,
            "endpoint_masked": mask_endpoint(endpoint) if endpoint else "all endpoints",
            "returncode": result.returncode,
            "detail": (result.stdout or result.stderr or "").strip()[:240],
        }

    def enable_tcpip(self, port=None, *, serial=None, timeout=12):
        port = validate_port(port)
        args = ["-s", validate_serial(serial), "tcpip", str(port)] if serial else ["tcpip", str(port)]
        result = self.runner.run("adb", args, timeout=timeout)
        text = f"{result.stdout} {result.stderr}".lower()
        ok = result.ok and ("restarting" in text or "tcpip" in text)
        return {
            "success": ok,
            "port": port,
            "returncode": result.returncode,
            "detail": (result.stdout or result.stderr or "").strip()[:240],
        }

    def pair(self, endpoint, pairing_code, timeout=20):
        endpoint = validate_endpoint(endpoint)
        code = validate_pairing_code(pairing_code)
        raw = self.runner.run("adb", ["pair", endpoint], timeout=timeout, input_text=code + "\n")
        result = self._redact(raw, code)
        text = f"{result.stdout} {result.stderr}".lower()
        ok = result.ok and ("successfully paired" in text or "paired" in text)
        return {
            "success": ok,
            "endpoint": endpoint,
            "endpoint_masked": mask_endpoint(endpoint),
            "returncode": result.returncode,
            "detail": (result.stdout or result.stderr or "").strip()[:240],
            "pairing_code": "[REDACTED]",
        }

    def mdns(self, timeout=12):
        result = self.runner.run("adb", ["mdns", "services"], timeout=timeout)
        text = f"{result.stdout} {result.stderr}".lower()
        if result.returncode == 127:
            return {
                "status": "unavailable", "endpoints": [], "errors": [result.stderr.strip()],
                "detail": "ADB is not installed or not on PATH.",
            }
        if "unknown command" in text or "unknown option" in text or "invalid command" in text:
            return {
                "status": "unsupported", "endpoints": [], "errors": [],
                "detail": "This ADB version does not support `adb mdns services`.",
            }
        if not result.ok:
            return {
                "status": "unavailable", "endpoints": [], "errors": [result.stderr.strip() or "mDNS query failed"],
                "detail": "mDNS discovery could not be completed.",
            }
        return {
            "status": "ok",
            "endpoints": parse_mdns_services(result.stdout),
            "errors": [],
            "detail": "Services are advertisements only; no connection was attempted.",
        }

    def capability(self, timeout=12):
        """Describe tool availability without triggering any network discovery."""
        available = bool(self.runner.runner.locate("adb"))
        return TransportAssessment(
            transport="wifi_adb",
            supported=available,
            status="available" if available else "unavailable",
            detail=(
                "ADB TCP/IP actions are available. Use the Scan mDNS button to query "
                "advertised services explicitly." if available
                else "ADB is not installed or not on PATH; Wi-Fi ADB is unavailable."
            ),
            capabilities={"connect": available, "disconnect": available,
                          "tcpip": available, "pair": available,
                          "mdns": "on_demand" if available else False},
            limitations=[
                ("Wi-Fi ADB requires same-network reachability; client isolation, guest "
                 "Wi-Fi, MiFi routing and local firewall rules can block it."),
                "Fastboot over Wi-Fi is not supported by stock tooling.",
                "mDNS is queried only when the technician selects Scan mDNS.",
            ],
        ).to_dict() | {
            "mdns_detail": "mDNS is available on demand; nothing was queried by this assessment.",
            "mdns_errors": redact_mapping([]),
        }


__all__ = ["WiFiADBTransport", "normalize_state", "parse_mdns_services"]
