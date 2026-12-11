"""Zero-typing wireless ADB setup.

Two paths are offered:

1. Handover with the USB cable: the phone Wi-Fi address is read from the
   device, ``adb tcpip`` is switched on and ``adb connect`` runs. No address,
   port or code is typed.
2. Pairing: the pairing port is read from ``adb mdns services`` so only the
   six-digit code that Android shows on the phone is typed. Android offers no
   way to read that code, so it can never be filled in automatically.

Every action keeps the existing permission, rate-limit and audit rules.
"""

from __future__ import annotations

import ipaddress
import time

from app.services.diagnostics.redaction import mask_identifier

from .validation import (
    ConnectivityValidationError,
    mask_endpoint,
    validate_endpoint,
    validate_pairing_code,
    validate_port,
    validate_serial,
)

PAIRING_SERVICE = "_adb-tls-pairing"
CONNECT_SERVICE = "_adb-tls-connect"


class WirelessSetupError(ValueError):
    """Raised when the automatic wireless setup cannot continue."""


def endpoint_host(endpoint):
    return str(endpoint or "").rsplit(":", 1)[0]


def parse_mdns_services(output):
    """Return pairing and connection endpoints advertised by ADB mDNS."""
    pairing: list[dict] = []
    connect: list[dict] = []
    seen = set()
    for raw_line in str(output or "").splitlines():
        line = raw_line.strip()
        if not line or line.lower().startswith("list of"):
            continue
        tokens = line.split()
        if len(tokens) < 3:
            continue
        service = next(
            (token for token in tokens if token.lower().startswith("_adb-tls")), ""
        )
        if not service:
            continue
        endpoint = None
        for token in reversed(tokens):
            try:
                endpoint = validate_endpoint(token)
                break
            except ConnectivityValidationError:
                continue
        if endpoint is None:
            continue
        kind = "pairing" if "pairing" in service.lower() else "connect"
        key = (kind, endpoint)
        if key in seen:
            continue
        seen.add(key)
        item = {
            "name": tokens[0],
            "service": service,
            "endpoint": endpoint,
            "endpoint_masked": mask_endpoint(endpoint),
            "port": int(endpoint.rsplit(":", 1)[1]),
        }
        (pairing if kind == "pairing" else connect).append(item)
    return pairing, connect


def _usable_ipv4(value):
    try:
        address = ipaddress.ip_address(str(value or "").strip())
    except ValueError:
        return ""
    if address.version != 4 or address.is_loopback or address.is_unspecified:
        return ""
    return str(address)


def find_wifi_address(text):
    """Return the device Wi-Fi IPv4 address from ``ip`` command output."""
    lines = str(text or "").splitlines()
    # ``ip route`` marks the local address with ``src``; prefer that value.
    for raw_line in lines:
        tokens = raw_line.split()
        if "src" in tokens:
            index = tokens.index("src") + 1
            if index < len(tokens):
                address = _usable_ipv4(tokens[index])
                if address:
                    return address
    for raw_line in lines:
        if "inet " not in raw_line:
            continue
        tokens = raw_line.replace("/", " ").split()
        index = tokens.index("inet") + 1
        if index < len(tokens):
            address = _usable_ipv4(tokens[index])
            if address:
                return address
    return ""


class WirelessSetupService:
    """Discover, pair, connect and hand over without manual addresses."""

    def __init__(self, connectivity, sleep=time.sleep):
        self.connectivity = connectivity
        self._sleep = sleep

    # ----------------------------------------------------------------- helpers
    def _identity(self, identity=None):
        return self.connectivity._identity(identity)

    def _require(self, identity, action):
        permission = {
            "view": "diagnostics.view",
            "run": "diagnostics.run",
        }[action]
        try:
            self.connectivity.rbac.require(self._identity(identity)["role"], permission)
        except PermissionError:
            self.connectivity.audit_blocked(
                identity, action="view" if action == "view" else "connect",
                reason="permission_denied",
            )
            raise

    def _record(self, action, identity, outcome, *, target="", **details):
        self.connectivity._record(
            f"wireless.{action}", identity, outcome, target_id=target, **details
        )

    def _adb_devices(self):
        result = self.connectivity.wifi.runner.run(
            "adb", ["devices"], timeout=self.connectivity.config.discovery_timeout_seconds
        )
        rows = []
        for line in str(result.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2:
                rows.append({"serial": parts[0], "state": parts[1]})
        return rows

    def _mdns(self):
        result = self.connectivity.wifi.runner.run(
            "adb", ["mdns", "services"],
            timeout=self.connectivity.config.discovery_timeout_seconds,
        )
        text = f"{result.stdout} {result.stderr}".lower()
        if result.returncode == 127:
            return {"status": "unavailable", "pairing": [], "connect": [],
                    "detail": "ADB was not found. Install Android platform tools."}
        if "unknown command" in text or "unknown option" in text:
            return {"status": "unsupported", "pairing": [], "connect": [],
                    "detail": "This ADB version does not support mDNS discovery."}
        if not result.ok:
            return {"status": "unavailable", "pairing": [], "connect": [],
                    "detail": (result.stderr or "mDNS discovery failed").strip()[:240]}
        pairing, connect = parse_mdns_services(result.stdout)
        return {"status": "ok", "pairing": pairing, "connect": connect, "detail": ""}

    def _usb_serials(self):
        return [
            row for row in self._adb_devices()
            if ":" not in row["serial"] and row["state"] == "device"
        ]

    def _pick_serial(self, serial=None):
        if serial:
            return validate_serial(serial)
        rows = self._usb_serials()
        if not rows:
            states = {row["state"] for row in self._adb_devices() if ":" not in row["serial"]}
            if states:
                raise WirelessSetupError(
                    "USB debugging is not authorized. Unlock the phone and accept the USB debugging prompt."
                )
            raise WirelessSetupError(
                "Connect the phone with a USB cable first. This path uses the cable one time."
            )
        if len(rows) > 1:
            raise WirelessSetupError(
                "More than one USB device is connected. Select the serial to use."
            )
        return validate_serial(rows[0]["serial"])

    def _wifi_address(self, serial):
        runner = self.connectivity.wifi.runner
        for args in (["ip", "route"], ["ip", "-f", "inet", "addr", "show", "wlan0"]):
            result = runner.run(
                "adb", ["-s", serial, "shell", *args],
                timeout=self.connectivity.config.connect_timeout_seconds,
            )
            if result.returncode != 0:
                continue
            address = find_wifi_address(result.stdout)
            if address:
                return address
        return ""

    def _state_of(self, endpoint):
        for row in self._adb_devices():
            if row["serial"] == endpoint:
                return row["state"]
        return "unknown"

    # ----------------------------------------------------------------- actions
    def discover(self, identity=None):
        """Report pairing, connection and USB candidates without changing state."""
        self._require(identity, "view")
        found = self._mdns()
        usb = [
            {"serial": row["serial"], "serial_masked": mask_identifier(row["serial"])}
            for row in self._usb_serials()
        ]
        return {
            "status": found["status"],
            "detail": found["detail"],
            "pairing": found["pairing"],
            "connect": found["connect"],
            "usb": usb,
            "note": "Pairing ports are read from ADB mDNS. The six-digit code is shown only on the phone.",
        }

    def pair(self, identity=None, pairing_code=None, endpoint=None):
        """Pair and connect using a discovered port and the phone's code."""
        self._require(identity, "run")
        code = validate_pairing_code(pairing_code)
        if not endpoint:
            found = self._mdns()
            candidates = found["pairing"]
            if not candidates:
                raise WirelessSetupError(
                    "No pairing service found. Open Wireless debugging on the phone and keep that screen open, then try again."
                )
            if len(candidates) > 1:
                raise WirelessSetupError(
                    "More than one pairing service found. Select the endpoint to pair."
                )
            endpoint = candidates[0]["endpoint"]
        endpoint = validate_endpoint(endpoint)
        result = self.connectivity.pair(
            identity, endpoint=endpoint, pairing_code=code
        )
        payload = {"pairing": result, "connect": None}
        if not result["success"]:
            self._record(
                "pair", identity, "failed", target=mask_endpoint(endpoint),
                reason="pair_rejected",
            )
            return payload
        payload["connect"] = self._connect_after_pair(identity, endpoint)
        self._record(
            "pair", identity,
            "success" if payload["connect"].get("success") else "paired_not_connected",
            target=mask_endpoint(endpoint),
            connected=bool(payload["connect"].get("success")),
        )
        return payload

    def _connect_after_pair(self, identity, pairing_endpoint):
        host = endpoint_host(pairing_endpoint)
        for attempt in range(3):
            if attempt:
                self._sleep(1.2)
            found = self._mdns()
            match = next(
                (item for item in found["connect"] if endpoint_host(item["endpoint"]) == host),
                None,
            )
            if not match:
                continue
            try:
                return self.connectivity.connect(identity, endpoint=match["endpoint"])
            except ConnectivityValidationError as exc:
                return {"success": False, "detail": str(exc)}
        return {
            "success": False,
            "endpoint_masked": "",
            "detail": (
                "Paired, but no wireless debugging connection service appeared. "
                "Press Connect an already paired device in a few seconds."
            ),
        }

    def connect(self, identity=None):
        """Connect to every device that advertises wireless debugging."""
        self._require(identity, "run")
        found = self._mdns()
        if not found["connect"]:
            raise WirelessSetupError(
                "No wireless debugging connection service found. Pair the phone first, or turn Wireless debugging on again."
            )
        attempts = []
        for item in found["connect"]:
            try:
                attempts.append(self.connectivity.connect(identity, endpoint=item["endpoint"]))
            except ConnectivityValidationError as exc:
                attempts.append({"success": False, "detail": str(exc)})
        connected = [item for item in attempts if item.get("success")]
        return {"attempts": attempts, "connected": connected}

    def handover(self, identity=None, serial=None, port=None):
        """Switch a USB device to Wi-Fi ADB with no typed address or port."""
        self._require(identity, "run")
        port = validate_port(port or self.connectivity.config.tcpip_port)
        serial = self._pick_serial(serial)
        address = self._wifi_address(serial)
        if not address:
            raise WirelessSetupError(
                "The phone did not report a Wi-Fi address. Connect it to a Wi-Fi network first."
            )
        endpoint = f"{address}:{port}"
        tcpip = self.connectivity.tcpip(identity, port=port, serial=serial)
        attempts = []
        for delay in (0.0, 1.5, 3.0):
            if delay:
                self._sleep(delay)
            try:
                attempts.append(self.connectivity.connect(identity, endpoint=endpoint))
            except ConnectivityValidationError as exc:
                attempts.append({"success": False, "detail": str(exc)})
            if attempts[-1].get("success"):
                break
        state = self._state_of(endpoint)
        success = state == "device" or bool(attempts[-1].get("success"))
        self._record(
            "handover", identity, "success" if success else "failed",
            target=mask_endpoint(endpoint), port=port, state=state,
        )
        return {
            "success": success,
            "endpoint_masked": mask_endpoint(endpoint),
            "port": port,
            "state": state,
            "tcpip": tcpip,
            "attempts": attempts,
            "detail": (
                ""
                if success else
                (attempts[-1].get("detail") or "the phone did not answer on the Wi-Fi address")
            ),
        }


__all__ = [
    "WirelessSetupError",
    "WirelessSetupService",
    "find_wifi_address",
    "parse_mdns_services",
]
