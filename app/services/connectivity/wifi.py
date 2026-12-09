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


def classify_wifi_adb_connect_failure(output, returncode=0):
    """Classify ADB's explicit connect response without probing the network.

    The result is troubleshooting guidance, not proof of a network root cause.
    """
    message = str(output or "").lower()
    if returncode == 0 and ("connected to" in message or "already connected" in message):
        return {
            "code": "connected",
            "summary": "ADB reports that the wireless endpoint is connected.",
            "checks": [],
        }
    patterns = (
        (
            ("connection refused", "actively refused"),
            "connection_refused",
            "The endpoint refused the ADB connection.",
            [
                "Confirm the phone is showing the Wireless debugging screen and that the connect endpoint (not the pairing endpoint) was selected.",
                "Check that wireless debugging is still enabled and the advertised port has not changed.",
            ],
        ),
        (
            ("timed out", "timeout"),
            "connection_timeout",
            "The ADB connection attempt timed out.",
            [
                "Confirm the phone and workstation are on the same reachable network.",
                "Check guest Wi-Fi, client isolation, MiFi routing and local firewall rules.",
                "Rescan mDNS because wireless debugging ports can change.",
            ],
        ),
        (
            ("no route to host", "network is unreachable", "unreachable network"),
            "network_unreachable",
            "The workstation has no network route to the advertised endpoint.",
            [
                "Check that both devices are on the intended Wi-Fi network and subnet.",
                "Check VPN routing, guest-network isolation and access-point client isolation.",
            ],
        ),
        (
            ("unable to resolve host", "unknown host", "name or service not known"),
            "endpoint_resolution_failed",
            "The endpoint name could not be resolved.",
            [
                "Use the numeric host and port shown by a fresh mDNS scan.",
                "Check local DNS or mDNS visibility if a hostname is required.",
            ],
        ),
        (
            ("failed to connect", "cannot connect", "unable to connect"),
            "connection_failed",
            "ADB could not establish a connection to the endpoint.",
            [
                "Rescan mDNS and use the current connect-service endpoint.",
                "Confirm wireless debugging is enabled and the workstation can reach the phone.",
            ],
        ),
    )
    for fragments, code, summary, checks in patterns:
        if any(fragment in message for fragment in fragments):
            return {"code": code, "summary": summary, "checks": checks}
    return {
        "code": "adb_connect_failed",
        "summary": "ADB did not confirm a wireless connection; the output does not identify a specific cause.",
        "checks": [
            "Review the phone's Wireless debugging screen and use its current connect-service host and port.",
            "Check same-network reachability, guest Wi-Fi/client isolation and local firewall rules.",
            "Run a fresh mDNS scan; discovery is advisory and does not itself confirm reachability.",
        ],
    }


def parse_mdns_services(output):
    """Parse ADB mDNS advertisements without treating them as live connections.

    Accept host/port columns and host:port tokens, including bracketed IPv6.
    Unknown ADB-related service types are ignored rather than guessed.
    """
    results = []
    seen = set()
    for raw_line in (output or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of"):
            continue
        lowered = line.lower()
        pairing = any(alias in lowered for alias in _PAIRING_ALIASES)
        connecting = any(alias in lowered for alias in _CONNECT_ALIASES)
        if pairing == connecting:
            continue

        tokens = line.split()
        endpoint = None
        for token in reversed(tokens):
            if (
                (token.startswith("[") and "]:" in token)
                or (token.count(":") == 1 and token.rsplit(":", 1)[1].isdigit())
            ):
                candidate = token
            else:
                continue
            try:
                endpoint = validate_endpoint(candidate)
                break
            except ConnectivityValidationError:
                continue

        if endpoint is None and len(tokens) >= 3 and tokens[-1].isdigit():
            try:
                endpoint = validate_endpoint(f"{tokens[-2]}:{tokens[-1]}")
            except ConnectivityValidationError:
                pass
        if endpoint is None:
            continue

        service_kind = "pairing" if pairing else "connect"
        dedupe_key = (service_kind, endpoint)
        if dedupe_key in seen:
            continue
        seen.add(dedupe_key)

        results.append(DeviceEndpoint(
            serial=endpoint,
            transport="mdns_adb",
            connection_state="pairing_required" if pairing else "offline",
            endpoint=endpoint,
            discovery_source="adb mdns services",
            display_name=(_PAIRING_SERVICE if pairing else _CONNECT_SERVICE),
            properties={
                "service": _PAIRING_SERVICE if pairing else _CONNECT_SERVICE,
                "endpoint_masked": mask_endpoint(endpoint),
            },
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
        detail = (result.stdout or result.stderr or "").strip()[:240]
        return {
            "success": ok,
            "endpoint": endpoint,
            "endpoint_masked": mask_endpoint(endpoint),
            "returncode": result.returncode,
            "detail": detail,
            "diagnosis": classify_wifi_adb_connect_failure(
                f"{result.stdout or ''} {result.stderr or ''}", result.returncode
            ),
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


__all__ = [\n    "WiFiADBTransport", "classify_wifi_adb_connect_failure",\n    "normalize_state", "parse_mdns_services",\n]
