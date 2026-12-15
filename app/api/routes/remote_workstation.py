"""HTTP routes for the Phase 24 remote workstation.

This mixin owns the request/response shaping and the WebSocket handshake for
remote sessions. Capture, protocol and evidence handling stay in
``app.services.remote_workstation``.
"""

import base64
import hashlib
import re
import struct

from app.api.errors import APIError
from app.services.remote_workstation.stream import StreamError


class RemoteWorkstationRoutes:
    """Read, control, evidence and stream endpoints for remote sessions."""

    def _get_remote(self, path, query):
        if not path.startswith("/api/remote"):
            return None
        return 200, self._remote_get(path, query)

    @property
    def remote_qr(self):
        return getattr(self.server, "remote_qr", None)

    def _require_qr(self):
        service = self.remote_qr
        if service is None:
            raise APIError(409, "QR connection is not available on this server")
        if not getattr(getattr(self.remote, "config", None), "enabled", False):
            raise APIError(409, "Remote workstation feature is disabled")
        return service

    def _qr_base_url(self):
        host = self.headers.get("Host", "").strip()
        # Accept only a plain host[:port] (or [IPv6]:port). The Host header is
        # client-controlled, so reject anything that could turn the QR into a
        # link to another origin and leak the one-time token.
        if not re.fullmatch(r"[A-Za-z0-9._-]+(?::\d{1,5})?", host) and not re.fullmatch(
            r"\[[0-9A-Fa-f:.]+\](?::\d{1,5})?", host
        ):
            host = f"{self.server.server_address[0]}:{self.server.server_address[1]}"
        # local-only server; prefer http
        return f"http://{host}"

    @staticmethod
    def _remote_part(path, index):
        parts = path.strip("/").split("/")
        return parts[index] if len(parts) > index else ""

    def _remote_get(self, path, query):
        service = self.remote
        if path == "/api/remote/status":
            return service.status(self._identity(query=query))
        if path == "/api/remote/devices":
            return service.devices(self._identity(query=query))
        if path.startswith("/api/remote/qr/"):
            attempt_id = self._remote_part(path, 3)
            action = self._remote_part(path, 4)
            if action == "status":
                identity = self._identity(query=query, permission="diagnostics.view")
                return self._require_qr().status(identity, attempt_id)
            if action == "public-status":
                # Phone page polls with the one-time token (possession proof); no session auth.
                token = self._query_value(query, "t") or ""
                return self._require_qr().status_for_token(attempt_id, token)
            if action == "page":
                # Handled as HTML by _serve_page/_remote_qr_page; keep for completeness.
                raise APIError(404, "use /remote/connect/{attempt_id}?t=...")
        if path == "/api/remote/evidence":
            identity = self._identity(query=query, permission="diagnostics.view")
            limit = self._as_int(
                self._query_value(query, "limit") or "50", "limit"
            )
            return service.evidence(
                identity,
                session_id=self._query_value(query, "session_id"),
                limit=limit,
            )
        if path.startswith("/api/remote/evidence/"):
            identity = self._identity(query=query, permission="diagnostics.view")
            evidence_id = self._remote_part(path, 3)
            return self._remote_evidence_record(identity, evidence_id)
        if path.startswith("/api/remote/sessions/"):
            identity = self._identity(query=query, permission="diagnostics.view")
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
        if path == "/api/remote/sessions":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 201, service.connect(
                identity,
                body.get("device_ref"),
                consent=body.get("consent") is True,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if path == "/api/remote/qr":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 201, self._require_qr().create(
                identity,
                session_id=body.get("session_id"),
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
                base_url=self._qr_base_url(),
            )
        if path.startswith("/api/remote/qr/"):
            attempt_id = self._remote_part(path, 3)
            action = self._remote_part(path, 4)
            if action == "cancel":
                identity = self._identity(body=body, permission="diagnostics.run")
                return 200, self._require_qr().cancel(identity, attempt_id, reason=str(body.get("reason") or "cancelled"))
            if action == "regenerate":
                identity = self._identity(body=body, permission="diagnostics.run")
                return 200, self._require_qr().regenerate(identity, attempt_id, base_url=self._qr_base_url())
            if action == "redeem":
                # Phone-side confirmation. Token proves possession (single-use, short-lived).
                token = str(body.get("token") or "")
                source_ip = str(self.client_address[0]) if getattr(self, "client_address", None) else ""
                return 200, self._require_qr().redeem(attempt_id, token, source_ip=source_ip)
            if action == "complete":
                # Workstation-side completion: requires authenticated operator and a real ADB device.
                identity = self._identity(body=body, permission="diagnostics.run")
                return 200, self._require_qr().complete_with_device(identity, attempt_id, device_ref=body.get("device_ref"))
            raise APIError(404, f"unknown remote QR endpoint: {path}")
        if not path.startswith("/api/remote/sessions/"):
            raise APIError(404, f"unknown remote workstation endpoint: {path}")
        session_id = self._remote_part(path, 3)
        action = self._remote_part(path, 4)
        if action == "start":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.start(identity, session_id)
        if action in {"stop", "abort"}:
            identity = self._identity(body=body, permission="diagnostics.run")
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
            identity = self._identity(body=body, permission="diagnostics.run")
            command = body.get("command")
            if not isinstance(command, dict):
                command = body
            return 200, service.input(identity, session_id, command)
        if action == "stream-ticket":
            identity = self._identity(body=body, permission="diagnostics.view")
            return 200, service.issue_stream_ticket(identity, session_id)
        if action == "screenshot":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.screenshot(
                identity, session_id,
                case_reference=body.get("case_reference"),
                diagnostic_session_id=body.get("diagnostic_session_id"),
            )
        if action == "record" and self._remote_part(path, 5) == "start":
            identity = self._identity(body=body, permission="diagnostics.run")
            return 200, service.record_start(identity, session_id)
        if action == "record" and self._remote_part(path, 5) == "stop":
            identity = self._identity(body=body, permission="diagnostics.run")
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
        identity = self._identity(query=query, permission="diagnostics.view")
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
