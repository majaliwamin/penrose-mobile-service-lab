"""HTTP routes for the Phase 24 remote workstation.

This mixin owns the request/response shaping and the WebSocket handshake for
remote sessions. Capture, protocol and evidence handling stay in
``app.services.remote_workstation``.
"""

import base64
import hashlib
import ipaddress
import os
import struct
from urllib.parse import urlsplit

from app.api.errors import APIError
from app.services.remote_workstation.lan import lan_addresses
from app.services.remote_workstation.stream import StreamError


class RemoteWorkstationRoutes:
    """Read, control, evidence and stream endpoints for remote sessions."""

    def _get_remote(self, path, query):
        if not path.startswith("/api/remote"):
            return None
        return 200, self._remote_get(path, query)

    @staticmethod
    def _remote_part(path, index):
        parts = path.strip("/").split("/")
        return parts[index] if len(parts) > index else ""

    @staticmethod
    def _lan_url_hint(host):
        """Suggest the workstation's LAN URL when the request used loopback."""
        addresses = lan_addresses()
        if not addresses:
            return ""
        port = ""
        if host and ":" in host:
            candidate = host.rsplit(":", 1)[1]
            if candidate.isdigit():
                port = ":" + candidate
        return f"; use http://{addresses[0]}{port} or set PENROSE_WORKSTATION_URL"

    def _remote_get(self, path, query):
        service = self.remote
        if path.startswith("/api/remote/sessions/") and self._remote_part(path, 4) == "browser-qr":
            identity = self._remote_identity(query=query, permission="diagnostics.view")
            session_id = self._remote_part(path, 3)
            self.remote._owned(identity, self.remote._session(session_id))
            attempt_id = self._remote_part(path, 5)
            if self._remote_part(path, 6) == "status":
                return self.remote.browser_pairing.status(attempt_id, session_id=session_id)
        if path == "/api/remote/status":
            return service.status(self._remote_identity(query=query))
        if path == "/api/remote/devices":
            return service.devices(self._remote_identity(query=query))
        if path == "/api/remote/evidence":
            identity = self._remote_identity(query=query, permission="diagnostics.view")
            limit = self._as_int(
                self._query_value(query, "limit") or "50", "limit"
            )
            return service.evidence(
                identity,
                session_id=self._query_value(query, "session_id"),
                limit=limit,
            )
        if path.startswith("/api/remote/evidence/"):
            identity = self._remote_identity(query=query, permission="diagnostics.view")
            evidence_id = self._remote_part(path, 3)
            return self._remote_evidence_record(identity, evidence_id)
        if path.startswith("/api/remote/sessions/") and self._remote_part(path, 4) == "qr":
            identity = self._remote_identity(query=query, permission="diagnostics.view")
            session_id = self._remote_part(path, 3)
            self.remote._owned(identity, self.remote._session(session_id))
            attempt_id = self._remote_part(path, 5)
            if self._remote_part(path, 6) == "status":
                return self.remote.enrollment.status(attempt_id, session_id=session_id)
        if path.startswith("/api/remote/sessions/"):
            identity = self._remote_identity(query=query, permission="diagnostics.view")
            session_id = self._remote_part(path, 3)
            action = self._remote_part(path, 4)
            if action == "snapshot":
                return service.live_snapshot(
                    identity,
                    session_id,
                    session_token=self._query_value(query, "session_token") or "",
                )
            return service.refresh(identity, session_id)
        raise APIError(404, f"unknown remote workstation endpoint: {path}")

    def _remote_evidence_record(self, identity, evidence_id):
        path, record = self.remote.evidence_file(identity, evidence_id)
        public = dict(record)
        public["url"] = f"/api/remote/evidence/{evidence_id}/file"
        public["exists"] = path.is_file()
        return public

    def _remote_post(self, path, body):
        service = self.remote
        if path == "/api/remote/browser/redeem":
            try:
                return 200, service.browser_pairing.redeem(
                    attempt_id=body.get("attempt_id"), token=body.get("token")
                )
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc
        if path == "/api/remote/browser/profile":
            try:
                return 200, service.browser_pairing.report(
                    attempt_id=body.get("attempt_id"),
                    browser_token=body.get("browser_token"),
                    profile=body.get("profile"),
                )
            except ValueError as exc:
                raise APIError(403, str(exc)) from exc
        if path.startswith("/api/remote/sessions/") and path.endswith("/browser-qr"):
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            session_id = self._remote_part(path, 3)
            session = service._session(session_id)
            service._owned(identity, session)
            endpoint = os.environ.get("PENROSE_WORKSTATION_URL", "").strip().rstrip("/")
            if not endpoint:
                host = self.headers.get("Host", "").strip()
                if not host or any(ch in host for ch in "\\r\\n/\\\\"):
                    raise APIError(400, "invalid workstation Host header")
                endpoint = "https://" + host
            parsed = urlsplit(endpoint)
            if parsed.scheme != "https" or not parsed.hostname:
                raise APIError(400, "browser QR pairing requires a valid HTTPS PENROSE_WORKSTATION_URL")
            try:
                address = ipaddress.ip_address(parsed.hostname)
                if address.is_loopback or address.is_unspecified:
                    raise APIError(409, "browser QR pairing requires a reachable HTTPS hostname")
            except ValueError:
                if parsed.hostname.lower() == "localhost":
                    raise APIError(409, "browser QR pairing requires a reachable HTTPS hostname")
            try:
                return 201, service.browser_pairing.create(
                    session_id=session_id, endpoint=endpoint
                )
            except ValueError as exc:
                raise APIError(503, str(exc)) from exc
        if path == "/api/remote/browser-sessions":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            session = service.create_qr_session(
                identity,
                consent=body.get("consent") is True,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
            endpoint = os.environ.get("PENROSE_WORKSTATION_URL", "").strip().rstrip("/")
            if not endpoint:
                host = self.headers.get("Host", "").strip()
                if not host or any(ch in host for ch in "\\r\\n/\\\\"):
                    service.stop(identity, session["session_id"], reason="qr_setup_failed")
                    raise APIError(400, "invalid workstation Host header")
                endpoint = "https://" + host
            parsed = urlsplit(endpoint)
            if parsed.scheme != "https" or not parsed.hostname:
                service.stop(identity, session["session_id"], reason="qr_setup_failed")
                raise APIError(400, "browser QR pairing requires a valid HTTPS workstation URL")
            try:
                address = ipaddress.ip_address(parsed.hostname)
                if address.is_loopback or address.is_unspecified:
                    raise APIError(409, "browser QR pairing requires a reachable HTTPS hostname")
            except ValueError:
                if parsed.hostname.lower() == "localhost":
                    raise APIError(409, "browser QR pairing requires a reachable HTTPS hostname")
            try:
                enrollment = service.browser_pairing.create(
                    session_id=session["session_id"], endpoint=endpoint
                )
                return 201, {"session": session, "enrollment": enrollment}
            except ValueError as exc:
                service.stop(identity, session["session_id"], reason="qr_setup_failed")
                raise APIError(503, str(exc)) from exc
        if path == "/api/remote/qr-sessions":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            session = service.create_qr_session(
                identity,
                consent=body.get("consent") is True,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
            endpoint = os.environ.get("PENROSE_WORKSTATION_URL", "").strip().rstrip("/")
            if not endpoint:
                host = self.headers.get("Host", "").strip()
                if not host or any(ch in host for ch in "\\r\\n/\\\\"):
                    raise APIError(400, "invalid workstation Host header")
                hostname = host.rsplit(":", 1)[0].strip("[]").lower()
                if hostname in {"localhost", "127.0.0.1", "::1"}:
                    raise APIError(
                        409,
                        "QR connection requires a LAN-reachable workstation URL"
                        + self._lan_url_hint(host),
                    )
                endpoint = "http://" + host
            parsed = urlsplit(endpoint)
            if parsed.scheme not in {"http", "https"} or not parsed.hostname:
                raise APIError(400, "PENROSE_WORKSTATION_URL must be a valid HTTP(S) URL")
            dev_http = (
                str(os.environ.get("PENROSE_ENV", "")).strip().lower()
                in {"development", "dev", "local"}
                and str(os.environ.get("PENROSE_QR_DEV_ACCESS", "")).strip().lower()
                in {"1", "true", "yes", "on"}
            )
            if parsed.scheme != "https" and not dev_http:
                service.stop(identity, session["session_id"], reason="qr_setup_failed")
                raise APIError(
                    400,
                    "QR enrollment requires HTTPS; plain HTTP is permitted only "
                    "with explicit development-mode QR access enabled",
                )
            try:
                ip = ipaddress.ip_address(parsed.hostname)
                if ip.is_loopback or ip.is_unspecified:
                    raise APIError(409, "QR connection cannot use a loopback or wildcard address")
            except ValueError:
                if parsed.hostname.lower() == "localhost":
                    raise APIError(409, "QR connection requires a LAN-reachable workstation URL")
            try:
                rendezvous = service.prepare_lan_enrollment(
                    identity, session["session_id"], advertised_host=parsed.hostname
                )
                enrollment = service.enrollment.create(
                    session_id=session["session_id"],
                    actor=identity["actor"],
                    endpoint=endpoint,
                    session_token=session["session_token"],
                    stream_host=rendezvous["host"],
                    stream_port=rendezvous["port"],
                    tls_fingerprint=rendezvous["tls_fingerprint"],
                )
                return 201, {"session": session, "enrollment": enrollment}
            except ValueError as exc:
                service.stop(identity, session["session_id"], reason="qr_setup_failed")
                raise APIError(503, str(exc)) from exc
        if path == "/api/remote/sessions":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            return 201, service.connect(
                identity,
                body.get("device_ref"),
                consent=body.get("consent") is True,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if path == "/api/remote/enrollment/redeem":
            try:
                return 200, service.enrollment.redeem(
                    attempt_id=body.get("attempt_id"),
                    token=body.get("token"),
                    session_id=body.get("session_id"),
                )
            except ValueError as exc:
                raise APIError(400, str(exc)) from exc
        if not path.startswith("/api/remote/sessions/"):
            raise APIError(404, f"unknown remote workstation endpoint: {path}")
        session_id = self._remote_part(path, 3)
        action = self._remote_part(path, 4)
        if action == "qr" and not self._remote_part(path, 5):
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            session = service._session(session_id)
            service._owned(identity, session)
            if session.state not in {"connected", "streaming", "interrupted"}:
                raise APIError(409, "workstation session must be active before QR enrollment")
            endpoint = os.environ.get("PENROSE_WORKSTATION_URL", "").strip().rstrip("/")
            if not endpoint:
                host = self.headers.get("Host", "").strip()
                if not host or any(ch in host for ch in "\\r\\n/\\\\"):
                    raise APIError(400, "invalid workstation Host header")
                hostname = host.rsplit(":", 1)[0].strip("[]").lower()
                if hostname in {"localhost", "127.0.0.1", "::1"}:
                    raise APIError(
                        409,
                        "QR connection needs a LAN-reachable workstation URL; open Penrose using its LAN IP or set PENROSE_WORKSTATION_URL"
                        + self._lan_url_hint(host),
                    )
                try:
                    if ipaddress.ip_address(hostname).is_loopback:
                        raise APIError(409, "QR endpoint cannot use a loopback address")
                except ValueError:
                    pass
                endpoint = "http://" + host
            parsed_endpoint = urlsplit(endpoint)
            if parsed_endpoint.scheme not in {"http", "https"} or not parsed_endpoint.hostname:
                raise APIError(400, "PENROSE_WORKSTATION_URL must be a valid HTTP(S) URL")
            dev_http = (
                str(os.environ.get("PENROSE_ENV", "")).strip().lower()
                in {"development", "dev", "local"}
                and str(os.environ.get("PENROSE_QR_DEV_ACCESS", "")).strip().lower()
                in {"1", "true", "yes", "on"}
            )
            if parsed_endpoint.scheme != "https" and not dev_http:
                raise APIError(
                    400,
                    "QR enrollment requires HTTPS; plain HTTP is permitted only "
                    "with explicit development-mode QR access enabled",
                )
            try:
                endpoint_ip = ipaddress.ip_address(parsed_endpoint.hostname)
                if endpoint_ip.is_loopback or endpoint_ip.is_unspecified:
                    raise APIError(409, "QR enrollment cannot advertise a loopback or wildcard workstation address")
            except ValueError:
                if parsed_endpoint.hostname.lower() == "localhost":
                    raise APIError(409, "QR enrollment requires a LAN-reachable workstation address")
            try:
                rendezvous = service.prepare_lan_enrollment(
                    identity, session_id, advertised_host=parsed_endpoint.hostname
                )
                return 201, service.enrollment.create(
                    session_id=session_id,
                    actor=identity["actor"],
                    endpoint=endpoint,
                    session_token=session.token,
                    stream_host=rendezvous["host"],
                    stream_port=rendezvous["port"],
                    tls_fingerprint=rendezvous["tls_fingerprint"],
                )
            except ValueError as exc:
                raise APIError(503, str(exc)) from exc
        if action == "qr" and self._remote_part(path, 6) == "cancel":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            try:
                return 200, service.cancel_qr_enrollment(
                    identity, session_id, self._remote_part(path, 5)
                )
            except ValueError as exc:
                raise APIError(404, str(exc)) from exc
        if action == "start":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            return 200, service.start(identity, session_id)
        if action in {"stop", "abort"}:
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            reason = str(body.get("reason") or "").strip()[:120]
            if action == "abort":
                return 200, service.abort(identity, session_id, reason)
            return 200, service.stop(
                identity, session_id,
                reason=reason if reason in {
                    "technician_stopped", "technician_disconnect",
                    "power_button", "user_request",
                } else "technician_stopped",
            )
        if action == "input":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            command = body.get("command")
            if not isinstance(command, dict):
                command = body
            return 200, service.input(identity, session_id, command)
        if action == "stream-ticket":
            identity = self._remote_identity(body=body, permission="diagnostics.view")
            return 200, service.issue_stream_ticket(identity, session_id)
        if action == "screenshot":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            return 200, service.screenshot(
                identity, session_id,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if action == "record" and self._remote_part(path, 5) == "start":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            return 200, service.record_start(identity, session_id)
        if action == "record" and self._remote_part(path, 5) == "stop":
            identity = self._remote_identity(body=body, permission="diagnostics.run")
            return 200, service.record_stop(identity, session_id)
        raise APIError(404, f"unknown remote workstation endpoint: {path}")

    def _remote_websocket(self, path, query):
        ticket = self._query_value(query, "ticket") or ""
        _session, stream = self.remote.redeem_stream_ticket(ticket)
        key = self.headers.get("Sec-WebSocket-Key", "").strip()
        if (
            not key
            or self.headers.get("Upgrade", "").lower() != "websocket"
            or self.headers.get("Sec-WebSocket-Version", "").strip() != "13"
        ):
            raise APIError(400, "a WebSocket upgrade request is required")
        accept = base64.b64encode(hashlib.sha1(
            (key + "258EAFA5-E914-47DA-95CA-C5AB0DC85B11").encode("ascii")
        ).digest()).decode("ascii")
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True
        self.connection.settimeout(15)
        awaiting_keyframe = True
        try:
            stream.request_keyframe()
        except StreamError:
            pass
        try:
            while True:
                frame = stream.get(timeout=1.0)
                if frame is None:
                    if not stream.health().get("connected"):
                        break
                    continue
                kind = frame[4] if len(frame) > 5 else 0
                flags = frame[5] if len(frame) > 5 else 0
                if kind == 3:
                    if awaiting_keyframe and not (flags & 1):
                        continue
                    awaiting_keyframe = False
                elif kind not in {2, 5}:
                    continue
                self._ws_binary(frame)
        except (OSError, ValueError):
            pass
        finally:
            try:
                self.connection.close()
            except OSError:
                pass

    def _ws_binary(self, payload):
        length = len(payload)
        header = bytearray([0x82])
        if length < 126:
            header.append(length)
        elif length < 65536:
            header.append(126)
            header.extend(struct.pack("!H", length))
        else:
            header.append(127)
            header.extend(struct.pack("!Q", length))
        self.wfile.write(bytes(header))
        self.wfile.write(payload)
        self.wfile.flush()

    def _remote_evidence_file(self, path, query):
        evidence_id = self._remote_part(path, 3)
        identity = self._remote_identity(query=query, permission="diagnostics.view")
        file_path, record = self.remote.evidence_file(identity, evidence_id)
        try:
            data = file_path.read_bytes()
        except OSError as exc:
            raise APIError(404, "evidence file is missing") from exc
        self.send_response(200)
        self.send_header(
            "Content-Type", str(record.get("media_type") or "application/octet-stream")
        )
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header(
            "Content-Disposition",
            f'inline; filename="{record.get("file") or "evidence"}"',
        )
        self.end_headers()
        self.wfile.write(data)
