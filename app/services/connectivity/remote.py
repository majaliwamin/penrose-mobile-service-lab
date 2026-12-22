"""Reach a phone that is not on this network.

ADB has no internet transport. It needs one TCP path between this computer and
the phone. To mirror a phone on a different network, both sides join one
private virtual network (Tailscale, ZeroTier, WireGuard or a company VPN). The
phone then has a private address that this computer can reach.

This module reads that private address from the Tailscale app when it is
installed, finds the ADB port with a short bounded TCP probe of the Android
port range, and reuses the existing permission, rate-limit and audit rules for
``adb pair`` and ``adb connect``. It never opens a public port and never uses a
relay. A typed ``host`` or ``host:port`` always works, so any other VPN can be
used.

The six-digit pairing code is still typed by hand: Android shows it only on the
phone screen.
"""

from __future__ import annotations

import ipaddress
import json
import os
import shutil
import socket
import struct
import subprocess
import threading
import time
import zlib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from app.core.config import data_dir

from .validation import (
    ConnectivityValidationError,
    mask_endpoint,
    validate_endpoint,
    validate_pairing_code,
    validate_port,
)

PROBE_PORT_START = 30000
PROBE_PORT_END = 61000
PROBE_WORKERS = 1000
PROBE_TIMEOUT = 0.3
MAX_CONNECT_ATTEMPTS = 4
PROBE_CHUNK = 1500
PROBE_BUDGET_SECONDS = 25.0
QUICK_PORTS = (5555, 5556)
MAX_QUICK_ATTEMPTS = 2
PORT_CACHE_NAME = "remote_ports.json"
PORT_CACHE_LIMIT = 50
ADB_CNXN = 0x4E584E43
ADB_AUTH = 0x48545541
MAX_PAIR_ATTEMPTS = 6
CONNECTED_STATES = {"device", "unauthorized", "recovery", "sideload"}
TAILSCALE_TIMEOUT = 8
CGNAT = ipaddress.ip_network("100.64.0.0/10")

TAILSCALE_PATHS = (
    "/usr/bin/tailscale",
    "/usr/local/bin/tailscale",
    "/opt/homebrew/bin/tailscale",
    "/Applications/Tailscale.app/Contents/MacOS/Tailscale",
    r"C:\Program Files\Tailscale\tailscale.exe",
    r"C:\Program Files (x86)\Tailscale\tailscale.exe",
)

SETUP_STEPS = (
    "Install Tailscale on this computer and sign in (https://tailscale.com/download).",
    "Install the Tailscale app on the phone and sign in to the same account.",
    "Keep the phone awake and turn on Wireless debugging.",
    "Select the phone here and press Find port and connect.",
)


class RemoteAccessError(ValueError):
    """Raised when a remote private-network connection cannot continue."""


# --------------------------------------------------------------------- helpers
def find_tailscale():
    """Return the Tailscale program path, or an empty string."""
    found = shutil.which("tailscale")
    if found:
        return found
    for path in TAILSCALE_PATHS:
        if os.path.isfile(path):
            return path
    return ""


def mask_ip(value):
    """Show the first two IPv4 octets and hide the rest."""
    text = str(value or "")
    parts = text.split(".")
    if len(parts) == 4:
        return parts[0] + "." + parts[1] + ".\u2022.\u2022"
    return text[:2] + "\u2022" * 4 if text else ""


def parse_tailscale_status(text):
    """Return this node and the peer list from ``tailscale status --json``."""
    empty = {"self": None, "peers": []}
    try:
        data = json.loads(str(text or "") or "{}")
    except (TypeError, ValueError):
        return empty
    if not isinstance(data, dict):
        return empty

    def first_ipv4(entry):
        for value in entry.get("TailscaleIPs") or []:
            try:
                address = ipaddress.ip_address(str(value))
            except ValueError:
                continue
            if address.version == 4:
                return str(address)
        return ""

    peers = []
    for item in (data.get("Peer") or {}).values():
        if not isinstance(item, dict):
            continue
        address = first_ipv4(item)
        if not address:
            continue
        dns_name = str(item.get("DNSName") or "").rstrip(".")
        operating_system = str(item.get("OS") or "")
        peers.append(
            {
                "name": str(item.get("HostName") or dns_name or address),
                "dns_name": dns_name,
                "ip": address,
                "ip_masked": mask_ip(address),
                "os": operating_system,
                "online": bool(item.get("Online")),
                "android": operating_system.strip().lower() == "android",
            }
        )
    peers.sort(key=lambda item: (not item["android"], not item["online"], item["name"].lower()))

    own = data.get("Self") or {}
    self_info = None
    if isinstance(own, dict) and own:
        self_info = {
            "name": str(own.get("HostName") or ""),
            "ip": first_ipv4(own),
            "online": bool(own.get("Online", True)),
        }
    return {"self": self_info, "peers": peers}


def default_cache_path(connectivity):
    """Return the file that keeps one ADB port for each private address."""
    db_path = getattr(connectivity, "db_path", None)
    if db_path:
        return Path(db_path).parent / PORT_CACHE_NAME
    return data_dir() / PORT_CACHE_NAME


def load_port_cache(path):
    """Read the saved ports. A missing or broken file gives an empty map."""
    try:
        data = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    ports = data.get("ports") if isinstance(data, dict) else None
    if not isinstance(ports, dict):
        return {}
    clean = {}
    for host, value in ports.items():
        try:
            port = int(value)
        except (TypeError, ValueError):
            continue
        if isinstance(host, str) and host.strip() and 1 <= port <= 65535:
            clean[host.strip()] = port
    return clean


def save_port_cache(path, ports):
    """Write the saved ports. The write is atomic and never raises."""
    path = Path(path)
    kept = list(ports.items())[-PORT_CACHE_LIMIT:]
    payload = {"version": 1, "ports": dict(kept)}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".tmp")
        temp.write_text(json.dumps(payload, indent=2, sort_keys=True), encoding="utf-8")
        temp.replace(path)
    except OSError:
        return False
    return True


def format_endpoint(host, port):
    """Build a validated ``host:port`` ADB endpoint."""
    text = str(host or "").strip()
    if ":" in text and not text.startswith("["):
        text = f"[{text}]"
    return validate_endpoint(f"{text}:{int(port)}")


def _port_open(host, port, timeout=PROBE_TIMEOUT):
    """Return True when one TCP connection to ``port`` succeeds.

    ``SO_LINGER`` with a zero timeout sends a reset on close. Without it each
    socket stays in ``TIME_WAIT``, and a long search runs out of local ports.
    """
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_LINGER, struct.pack("ii", 1, 0))
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        return True
    except OSError:
        return False
    finally:
        sock.close()


def probe_ports(host, start=PROBE_PORT_START, end=PROBE_PORT_END,
                timeout=PROBE_TIMEOUT, workers=PROBE_WORKERS,
                chunk=PROBE_CHUNK, deadline=None, report=None):
    """Return the open TCP ports of ``host`` inside the Android port range.

    Android picks the wireless debugging port at random, so the range is tried.
    A phone that is off, asleep or firewalled answers nothing, so the search
    reports its progress and stops at ``deadline`` (a ``time.monotonic``
    value). ``report(checked, total, gave_up)`` receives each update.
    """
    ports = range(int(start), int(end))
    total = len(ports)
    found = []
    checked = 0

    with ThreadPoolExecutor(max_workers=max(1, int(workers))) as pool:
        for index in range(0, total, int(chunk)):
            if deadline is not None and time.monotonic() >= deadline:
                if report:
                    report(checked, total, True)
                return sorted(found)
            batch = ports[index:index + int(chunk)]
            results = pool.map(
                lambda port: port if _port_open(host, port, timeout) else 0, batch
            )
            found.extend(port for port in results if port)
            checked += len(batch)
            if report:
                report(checked, total, False)
    return sorted(found)


def looks_like_adb(host, port, timeout=2.0):
    """Return True when ``port`` answers the first ADB protocol message.

    Every ADB client opens with one ``CNXN`` packet. An ADB daemon answers with
    ``CNXN`` or ``AUTH``; other services do not. This check costs one round trip
    instead of the several seconds that ``adb connect`` needs to give up.
    """
    payload = b"host::features=shell_v2,cmd"
    header = struct.pack(
        "<6I", ADB_CNXN, 0x01000001, 256 * 1024, len(payload),
        zlib.crc32(payload) & 0xFFFFFFFF, ADB_CNXN ^ 0xFFFFFFFF,
    )
    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect((host, port))
        sock.sendall(header + payload)
        reply = sock.recv(4)
        return len(reply) == 4 and struct.unpack("<I", reply)[0] in (ADB_CNXN, ADB_AUTH)
    except OSError:
        return False
    finally:
        sock.close()


def scan_allowed(host):
    """Allow the port probe only for private or virtual private addresses."""
    text = str(host or "").strip()
    try:
        address = ipaddress.ip_address(text)
    except ValueError:
        try:
            resolved = socket.getaddrinfo(text, None, socket.AF_INET)
        except OSError:
            return False
        return all(scan_allowed(item[4][0]) for item in resolved)
    if address.version != 4:
        return address.is_private or address.is_link_local
    return address.is_private or address.is_link_local or address in CGNAT


class RemoteAccessService:
    """Find a phone on a private network and connect ADB to it."""

    def __init__(self, connectivity, probe=None, which=find_tailscale,
                 handshake=None, cache_path=None):
        self.connectivity = connectivity
        self._probe = probe or probe_ports
        self._which = which
        self._handshake = handshake or looks_like_adb
        self._cache_path = Path(cache_path) if cache_path else default_cache_path(connectivity)
        self._ports: dict[str, int] = {}
        self._ports_loaded = False
        self._seen: set[int] = set()
        self._last_scan: dict = {}
        self._lock = threading.Lock()
        self._search_started = 0.0
        self._scan_host = ""
        self._progress = {
            "active": False,
            "phase": "idle",
            "message": "No port search is running.",
            "checked": 0,
            "total": 0,
            "percent": 0,
            "seconds": 0.0,
            "host_masked": "",
            "range": f"{PROBE_PORT_START}-{PROBE_PORT_END - 1}",
        }

    # ----------------------------------------------------------------- helpers
    def _identity(self, identity=None):
        return self.connectivity._identity(identity)

    @staticmethod
    def _budget(value=None):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return PROBE_BUDGET_SECONDS
        return max(5.0, min(120.0, number))

    def _require(self, identity, action):
        permission = "diagnostics.view" if action == "view" else "diagnostics.run"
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
            f"remote.{action}", identity, outcome, target_id=target, **details
        )

    def _run(self, path, args):
        try:
            result = subprocess.run(
                [path, *args], capture_output=True, text=True,
                timeout=TAILSCALE_TIMEOUT, check=False, shell=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            return {"ok": False, "stdout": "", "detail": str(exc)[:240]}
        detail = (result.stderr or result.stdout or "").strip()[:240]
        return {"ok": result.returncode == 0, "stdout": result.stdout, "detail": detail}

    def _peers(self):
        path = self._which()
        if not path:
            return []
        result = self._run(path, ["status", "--json"])
        if not result["ok"]:
            return []
        return parse_tailscale_status(result["stdout"])["peers"]

    def _peer_host(self, name):
        wanted = str(name or "").strip().lower()
        for item in self._peers():
            if wanted in {item["name"].lower(), item["dns_name"].lower(), item["ip"]}:
                return item["ip"]
        return str(name or "").strip()

    def _target(self, peer=None, endpoint=None):
        """Return ``(host, port or None)`` for the requested device."""
        if endpoint:
            text = str(endpoint).strip()
            if not text:
                raise RemoteAccessError("Type the private address of the phone.")
            if text.count(":") == 1 and text.rsplit(":", 1)[1].isdigit():
                target = validate_endpoint(text)
                host, port = target.rsplit(":", 1)
                return host.strip("[]"), int(port)
            validate_endpoint(f"{text}:1")
            return text, None
        name = str(peer or "").strip()
        if not name:
            raise RemoteAccessError(
                "Select a device on the private network, or type its private address."
            )
        host = self._peer_host(name)
        if not host:
            raise RemoteAccessError("That device does not report a private address.")
        return host, None

    # ---------------------------------------------------------------- progress
    def _progress_set(self, *, active, phase, message, checked=0, total=0, host=""):
        with self._lock:
            self._progress.update(
                {
                    "active": bool(active),
                    "phase": phase,
                    "message": message,
                    "checked": int(checked),
                    "total": int(total),
                    "percent": round(100 * checked / total) if total else 0,
                    "host_masked": mask_ip(host) if host else "",
                    "range": f"{PROBE_PORT_START}-{PROBE_PORT_END - 1}",
                    "seconds": 0.0,
                }
            )

    def _report_scan(self, checked, total, gave_up):
        self._last_scan["checked"] = int(checked)
        self._last_scan["gave_up"] = bool(gave_up)
        message = f"Searching ports: {checked:,} of {total:,}"
        if gave_up:
            message = f"The port search ran out of time at {checked:,} of {total:,}"
        self._progress_set(
            active=not gave_up, phase="scan", message=message,
            checked=checked, total=total, host=self._scan_host,
        )

    def progress(self, identity=None):
        """Return the current state of the port search for the panel."""
        self._require(identity, "view")
        with self._lock:
            state = dict(self._progress)
            started = self._search_started
        if state.get("active") and started:
            state["seconds"] = round(time.monotonic() - started, 1)
        return state

    def _load_ports(self):
        """Read the saved ports once, so a restart keeps the fast path."""
        if self._ports_loaded:
            return
        self._ports_loaded = True
        for host, port in load_port_cache(self._cache_path).items():
            self._ports.setdefault(host, port)
            self._seen.add(port)

    def _remember(self, host, port):
        """Keep the port that worked for this address, and save it."""
        self._ports[host] = int(port)
        self._seen.add(int(port))
        save_port_cache(self._cache_path, self._ports)

    def _quick_ports(self, host):
        """Ports worth a direct try before the wide search."""
        self._load_ports()
        ports = []
        remembered = self._ports.get(host)
        if remembered:
            ports.append(remembered)
        for value in sorted(self._seen):
            if value not in ports:
                ports.append(value)
        for value in QUICK_PORTS:
            if value not in ports:
                ports.append(value)
        return ports[:MAX_QUICK_ATTEMPTS]

    def _scan(self, host, deadline=None):
        if not scan_allowed(host):
            raise RemoteAccessError(
                "The port search runs only on private addresses. Type the port that "
                "the phone shows, for example 192.168.1.20:43095."
            )
        self._scan_host = host
        self._last_scan = {}
        started = time.monotonic()
        self._progress_set(
            active=True, phase="scan", message="Searching ports…", host=host
        )
        ports = self._probe(host, deadline=deadline, report=self._report_scan)
        self._last_scan.update(
            {
                "range": f"{PROBE_PORT_START}-{PROBE_PORT_END - 1}",
                "seconds": round(time.monotonic() - started, 1),
                "open_ports": len(ports),
            }
        )
        return ports

    def _state_of(self, endpoint):
        result = self.connectivity.wifi.runner.run(
            "adb", ["devices"], timeout=self.connectivity.config.discovery_timeout_seconds
        )
        for line in str(result.stdout or "").splitlines()[1:]:
            parts = line.split()
            if len(parts) >= 2 and parts[0] == endpoint:
                return parts[1]
        return "unknown"

    def _connect_port(self, identity, host, port):
        target = format_endpoint(host, port)
        try:
            result = self.connectivity.connect(identity, endpoint=target)
        except ConnectivityValidationError as exc:
            return {
                "endpoint": target, "endpoint_masked": mask_endpoint(target),
                "port": port, "success": False, "state": "error", "detail": str(exc),
            }
        # ``adb connect`` can answer before the device is listed, so the state
        # of ``adb devices`` decides the result.
        state = self._state_of(target)
        success = state in CONNECTED_STATES
        detail = (result.get("detail") or "").strip()
        if not success and not detail:
            detail = "the port answered but ADB does not list the device"
        return {
            "endpoint": target,
            "endpoint_masked": mask_endpoint(target),
            "port": port,
            "success": success,
            "state": state,
            "detail": detail,
        }

    def _find_connect_port(self, identity, host, skip=(), budget_seconds=None):
        """Try the known ports first, then search inside the time budget."""
        attempts = []
        for value in self._quick_ports(host):
            if value in skip:
                continue
            self._progress_set(
                active=True, phase="quick", host=host,
                message=f"Trying the last known port {value}…",
            )
            outcome = self._connect_port(identity, host, value)
            attempts.append(outcome)
            if outcome["success"]:
                self._remember(host, value)
                self._progress_set(
                    active=False, phase="done", host=host,
                    message=f"Connected on port {value}.",
                )
                return outcome, attempts

        budget = self._budget(budget_seconds)
        deadline = time.monotonic() + budget
        tried = {item["port"] for item in attempts}
        scanned = [
            value for value in self._scan(host, deadline=deadline)
            if value not in skip and value not in tried
        ]
        if not scanned:
            self._progress_set(
                active=False, phase="failed", host=host,
                message=(
                    f"Nothing answered as ADB. The search stopped after "
                    f"{self._last_scan.get('seconds', budget)} seconds and "
                    f"{self._last_scan.get('checked', 0):,} ports."
                ),
            )
            return None, attempts

        likely = [value for value in scanned if self._handshake(host, value)]
        order = likely or scanned[:MAX_CONNECT_ATTEMPTS]
        for value in order[:MAX_CONNECT_ATTEMPTS]:
            self._progress_set(
                active=True, phase="connect", host=host,
                message=f"Port {value} answered. Connecting…",
            )
            outcome = self._connect_port(identity, host, value)
            attempts.append(outcome)
            if outcome["success"]:
                self._remember(host, value)
                self._progress_set(
                    active=False, phase="done", host=host,
                    message=f"Connected on port {value}.",
                )
                return outcome, attempts
        self._progress_set(
            active=False, phase="failed", host=host,
            message="Ports answered, but none accepted an ADB connection.",
        )
        return None, attempts

    # ----------------------------------------------------------------- actions
    def status(self, identity=None):
        """Report the private network and its devices without changing state."""
        self._require(identity, "view")
        path = self._which()
        if not path:
            return {
                "available": False,
                "tool": "",
                "self": None,
                "peers": [],
                "setup": list(SETUP_STEPS),
                "detail": (
                    "Tailscale is not installed on this computer. Install it, or type "
                    "a private address from another VPN."
                ),
            }
        result = self._run(path, ["status", "--json"])
        if not result["ok"]:
            return {
                "available": False,
                "tool": "tailscale",
                "self": None,
                "peers": [],
                "setup": list(SETUP_STEPS),
                "detail": result["detail"] or "Tailscale did not report a status.",
            }
        parsed = parse_tailscale_status(result["stdout"])
        payload = {
            "available": True,
            "tool": "tailscale",
            "self": parsed["self"],
            "peers": parsed["peers"],
            "setup": [],
            "detail": "",
            "note": (
                "ADB needs one network path. Both sides must join the same private "
                "network. No public port is opened and no relay is used."
            ),
        }
        self._record(
            "status", identity, "success",
            peer_count=len(parsed["peers"]),
            android_count=sum(1 for item in parsed["peers"] if item["android"]),
        )
        return payload

    def connect(self, identity=None, *, peer=None, endpoint=None, port=None,
                budget_seconds=None):
        """Find the ADB port on a private address and connect to it."""
        self._require(identity, "run")
        self._load_ports()
        host, wanted = self._target(peer, endpoint)
        self._search_started = time.monotonic()
        if port:
            wanted = validate_port(port, minimum=1)
        if wanted:
            attempt = self._connect_port(identity, host, wanted)
            success = attempt["success"]
            if success:
                self._remember(host, wanted)
            self._record(
                "connect", identity, "success" if success else "failed",
                target=mask_endpoint(format_endpoint(host, wanted)), port=wanted,
                state=attempt["state"],
            )
            return {
                "success": success,
                "endpoint_masked": attempt["endpoint_masked"],
                "port": wanted,
                "state": attempt["state"],
                "attempts": [attempt],
                "detail": attempt["detail"],
            }
        found, attempts = self._find_connect_port(
            identity, host, budget_seconds=budget_seconds
        )
        self._record(
            "connect", identity, "success" if found else "failed",
            target=f"{mask_ip(host)} (port search)", port=(found or {}).get("port"),
            scanned=bool(attempts), gave_up=bool(self._last_scan.get("gave_up")),
        )
        detail = ""
        if not found:
            detail = (
                "The port search ran out of time. Keep Wireless debugging on and the "
                "phone awake, or type the port that the phone shows."
                if self._last_scan.get("gave_up") else
                "No ADB port answered on that private address. Keep Wireless debugging "
                "on and the phone awake, then try again."
            )
        return {
            "success": bool(found),
            "endpoint_masked": (found or {}).get("endpoint_masked", ""),
            "port": (found or {}).get("port"),
            "state": (found or {}).get("state", "unknown"),
            "scan": self._last_scan,
            "attempts": attempts,
            "detail": detail,
        }

    def pair(self, identity=None, *, peer=None, endpoint=None, pairing_code=None,
             port=None, budget_seconds=None):
        """Pair and connect over the private network with the phone's code."""
        self._require(identity, "run")
        self._load_ports()
        code = validate_pairing_code(pairing_code)
        host, wanted = self._target(peer, endpoint)
        self._search_started = time.monotonic()
        if port:
            wanted = validate_port(port, minimum=1)
        if wanted:
            candidates = [wanted]
        else:
            deadline = time.monotonic() + self._budget(budget_seconds)
            scanned = self._scan(host, deadline=deadline)
            # A pairing port speaks the pairing protocol, not the ADB console one.
            pairing = [value for value in scanned if not self._handshake(host, value)]
            candidates = pairing or scanned
            if not candidates:
                self._progress_set(
                    active=False, phase="failed", host=host,
                    message=(
                        "Nothing answered as ADB. The search stopped after "
                        f"{self._last_scan.get('seconds', 0)} seconds and "
                        f"{self._last_scan.get('checked', 0):,} ports."
                    ),
                )
                raise RemoteAccessError(
                    "No pairing port answered on that private address. Open Wireless "
                    "debugging on the phone, keep it awake, then try again."
                )
        attempts = []
        paired_port = None
        for value in candidates[:MAX_PAIR_ATTEMPTS]:
            target = format_endpoint(host, value)
            result = self.connectivity.pair(
                identity, endpoint=target, pairing_code=code
            )
            attempts.append(
                {
                    "endpoint_masked": mask_endpoint(target),
                    "port": value,
                    "success": bool(result.get("success")),
                    "detail": (result.get("detail") or "").strip(),
                }
            )
            if attempts[-1]["success"]:
                paired_port = value
                break
        payload = {
            "success": False,
            "paired": paired_port is not None,
            "pairing_port": paired_port,
            "connect": None,
            "attempts": attempts,
            "detail": "",
        }
        if paired_port is None:
            last = (attempts[-1]["detail"] if attempts else "pairing failed")
            payload["detail"] = last or "Pairing failed. Check the six-digit code."
            self._record(
                "pair", identity, "failed",
                target=f"{mask_ip(host)} (port search)",
                attempts=len(attempts),
            )
            return payload

        found, connect_attempts = self._find_connect_port(
            identity, host, skip={paired_port}, budget_seconds=budget_seconds
        )
        payload["connect"] = found
        payload["connect_attempts"] = connect_attempts
        payload["success"] = bool(found)
        payload["detail"] = (
            ""
            if found
            else "Paired, but no ADB connection port answered. Press Find port and connect again."
        )
        self._record(
            "pair", identity, "success" if found else "paired_not_connected",
            target=mask_endpoint(format_endpoint(host, paired_port)),
            port=paired_port, connected=bool(found),
        )
        return payload


__all__ = [
    "SETUP_STEPS",
    "RemoteAccessError",
    "RemoteAccessService",
    "default_cache_path",
    "find_tailscale",
    "format_endpoint",
    "load_port_cache",
    "mask_ip",
    "parse_tailscale_status",
    "probe_ports",
    "save_port_cache",
    "scan_allowed",
]
