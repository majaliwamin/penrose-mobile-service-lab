"""Hardware verification and catalogue routes."""

import json
from pathlib import Path

from app.api.errors import APIError
from app.core.logging import get_logger
from app.services.diagnostics.hardware_catalogue import validate_hardware_catalogue

_log = get_logger("api.hardware")


class HardwareRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_hardware(self, path, query):
        if path == "/api/hardware/verification/targets":
            identity = self._identity(query=query, permission="diagnostics.view")
            targets = []
            for device in self.connectivity.devices(identity, include_target=False):
                device_id = device.get("device_id")
                identification = device.get("identification")
                if not isinstance(device_id, str) or not isinstance(identification, dict):
                    continue
                if str(device.get("freshness", "")).casefold() != "fresh":
                    continue
                detected = {}
                for field in ("manufacturer", "model", "variant"):
                    item = identification.get(field)
                    if not isinstance(item, dict) or item.get("status") != "detected":
                        break
                    value = item.get("value")
                    if not isinstance(value, str) or not value.strip():
                        break
                    detected[field] = value.strip()
                if len(detected) != 3:
                    continue
                targets.append({
                    "device_ref": self.server.pcb_verification.device_reference(device_id),
                    **detected,
                    "freshness": "Fresh",
                    "transport": device.get("transport", "unknown"),
                })
            return 200, {"targets": targets, "policy": "fresh_connected_device_and_detected_model_variant_only"}
        if path == "/api/hardware/verification":
            self._identity(query=query, permission="diagnostics.view")
            status_filter = self._query_value(query, "status")
            limit = self._as_int(self._query_value(query, "limit") or "100", "limit")
            return 200, {"records": self.server.pcb_verification.list_records(
                status=status_filter, limit=limit
            )}
        if path.startswith("/api/hardware/verification/") and path.endswith("/image"):
            self._identity(query=query, permission="diagnostics.view")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.evidence_image(record_id)

        if path == "/api/hardware/catalogue":
            self._identity(query=query, permission="diagnostics.view")
            catalogue_path = Path(__file__).resolve().parents[2] / "resources" / "hardware_intelligence" / "catalogue.json"
            try:
                raw_catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
                catalogue = validate_hardware_catalogue(raw_catalogue)
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                _log.exception("hardware catalogue could not be loaded")
                raise APIError(503, "hardware reference catalogue is unavailable or invalid") from exc
            return 200, {
                "schema_version": 1,
                "boards": catalogue["boards"],
                "sources": catalogue["sources"],
                "components": catalogue["components"],
                "nets": catalogue["nets"],
                "test_points": catalogue["test_points"],
                "repair_cases": catalogue["repair_cases"],
                "measurements": catalogue["measurements"],
                "viewer_capabilities": {
                    "zoom": True, "pan": True, "layer_selection": True,
                    "component_search": True, "net_tracing": False,
                    "verified_board_image_available": any(
                        bool(board.get("asset_path") and board.get("asset_sha256"))
                        for board in catalogue["boards"]
                    ),
                },
                "safety": {
                    "exact_board_revision_required": True,
                    "unverified_images_hidden": True,
                    "generated_images": False,
                    "guessed_coordinates": False,
                },
            }
        if path == "/api/hardware/board-image":
            identity = self._identity(query=query, permission="diagnostics.view")
            board_id = self._query_value(query, "board_id")
            side = self._query_value(query, "side") or "front"
            if side not in {"front", "back"}:
                raise APIError(400, "side must be front or back")
            catalogue_path = Path(__file__).resolve().parents[2] / "resources" / "hardware_intelligence" / "catalogue.json"
            try:
                raw_catalogue = json.loads(catalogue_path.read_text(encoding="utf-8"))
                catalogue = validate_hardware_catalogue(raw_catalogue)
            except (OSError, json.JSONDecodeError, TypeError, ValueError) as exc:
                _log.exception("hardware catalogue could not be loaded")
                raise APIError(503, "hardware reference catalogue is unavailable or invalid") from exc
            board = next((item for item in catalogue["boards"] if item["id"] == board_id), None)
            if board is None:
                raise APIError(404, "exact board reference was not found")
            verification_id = self._as_int(self._query_value(query, "verification_id") or "0", "verification_id")
            try:
                verification = self.server.pcb_verification.get(verification_id)
            except ValueError as exc:
                raise APIError(404, "approved physical PCB verification record was not found") from exc
            current_device_ref = self._query_value(query, "device_ref")
            remote_session_id = self._query_value(query, "remote_session_id")
            if not remote_session_id:
                raise APIError(409, "An active workstation session is required to view this device's board reference.")
            live_session = self.remote.refresh(identity, remote_session_id)
            live_device = live_session.get("device") or {}
            if live_session.get("state") != "streaming":
                raise APIError(409, "The workstation handset must remain connected while viewing its board reference.")
            if not current_device_ref or live_device.get("device_ref") != current_device_ref or verification.get("device_ref") != current_device_ref:
                raise APIError(409, "The selected approved PCB evidence was not captured from this workstation device.")
            if verification.get("remote_session_id") and verification.get("remote_session_id") != remote_session_id:
                raise APIError(409, "The approved PCB evidence belongs to a different QR workstation session.")
            exact_match = (
                verification.get("status") == "approved"
                and verification.get("manufacturer", "").casefold() == board["manufacturer"].casefold()
                and verification.get("model", "").casefold() == board["model"].casefold()
                and verification.get("variant", "").casefold() == board["variant"].casefold()
                and verification.get("board_revision", "").casefold() == board["board_revision"].casefold()
            )
            if not exact_match:
                raise APIError(409, "Select an independently approved physical PCB record matching this exact board revision.")
            asset_path = board.get("asset_path")
            asset_hash = board.get("asset_sha256")
            if not asset_path or not asset_hash:
                raise APIError(409, "No rights-cleared board image is curated for this exact revision.")
            if board.get("asset_side") != side:
                raise APIError(409, "A verified image for the selected PCB side is not curated.")
            root = catalogue_path.parent.resolve()
            asset = (root / asset_path).resolve()
            if root not in asset.parents or not asset.is_file():
                raise APIError(409, "The curated board image asset is missing or outside the catalogue asset directory.")
            if asset.stat().st_size > 20 * 1024 * 1024:
                raise APIError(413, "The curated board image exceeds the 20 MiB viewer limit.")
            import base64
            import hashlib
            import mimetypes
            image_bytes = asset.read_bytes()
            digest = hashlib.sha256(image_bytes).hexdigest()
            if digest.casefold() != asset_hash.casefold():
                raise APIError(409, "The curated board image failed its SHA-256 integrity check.")
            mime = mimetypes.guess_type(asset.name)[0]
            if mime not in {"image/png", "image/jpeg", "image/webp"}:
                raise APIError(409, "The curated board image must be PNG, JPEG or WebP.")
            source = next((item for item in catalogue["sources"] if item["id"] == board["source_id"]), {})
            return 200, {
                "board_id": board_id, "side": side,
                "image_width": board["asset_width"], "image_height": board["asset_height"],
                "data_uri": "data:" + mime + ";base64," + base64.b64encode(image_bytes).decode("ascii"),
                "sha256": digest,
                "source": {"title": source.get("title"), "publisher": source.get("publisher"),
                           "url": source.get("url"), "rights_basis": source.get("rights_basis")},
                "physical_revision_verified": True,
            }
        return None

    def _post_hardware(self, path, body):
        if path == "/api/hardware/verification":
            identity = self._identity(body=body, permission="diagnostics.view")
            submission = dict(body)
            remote_session_id = body.get("remote_session_id")
            if remote_session_id:
                # QR sessions expose Android build identity, not a verified model variant.
                # Keep the record pending and mark the variant as technician-supplied so
                # an independent administrator must verify the full physical identity.
                session = self.remote.refresh(identity, remote_session_id)
                device = session.get("device") or {}
                if session.get("state") != "streaming":
                    raise APIError(409, "The QR handset must be actively connected before submitting PCB evidence.")
                supplied_variant = body.get("variant")
                if not isinstance(supplied_variant, str) or not supplied_variant.strip():
                    raise APIError(400, "Enter the handset variant from its label or an authoritative service reference.")
                detected = {
                    "manufacturer": device.get("manufacturer") or "",
                    "model": device.get("model") or "",
                    "variant": supplied_variant.strip(),
                }
                if not detected["manufacturer"] or not detected["model"]:
                    raise APIError(409, "The QR handset has not reported manufacturer and model build identity.")
                submission["device_ref"] = device.get("device_ref")
                submission["identity_source"] = "qr_agent_reported_model_and_technician_variant_pending_review"
            else:
                targets = []
                for device in self.connectivity.devices(identity, include_target=False):
                    device_id = device.get("device_id")
                    identification = device.get("identification")
                    if not isinstance(device_id, str) or not isinstance(identification, dict):
                        continue
                    if str(device.get("freshness", "")).casefold() != "fresh":
                        continue
                    detected = {}
                    for field in ("manufacturer", "model", "variant"):
                        item = identification.get(field)
                        if not isinstance(item, dict) or item.get("status") != "detected":
                            break
                        value = item.get("value")
                        if not isinstance(value, str) or not value.strip():
                            break
                        detected[field] = value.strip()
                    if len(detected) == 3:
                        targets.append((
                            self.server.pcb_verification.device_reference(device_id),
                            detected,
                        ))
                device_ref = body.get("device_ref")
                match = next((item for item in targets if item[0] == device_ref), None)
                if match is None:
                    raise APIError(409, "The selected device is no longer freshly connected with independently detected model, manufacturer and variant.")
                detected = match[1]
                submission["identity_source"] = "fresh_device_detection"
            return 201, self.server.pcb_verification.submit(
                submission, actor=identity.get("actor", "local-user"),
                detected_identity=detected,
            )
        if path.startswith("/api/hardware/verification/") and path.endswith("/approve"):
            identity = self._identity(body=body, permission="diagnostics.view")
            if identity.get("role") != "administrator":
                raise PermissionError("administrator role is required for independent PCB evidence approval.")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.approve(
                record_id, verifier=identity.get("actor", "administrator"),
                confirm=body.get("confirm") is True,
                verification_reference=body.get("verification_reference"),
                verification_notes=body.get("verification_notes"),
            )
        if path.startswith("/api/hardware/verification/") and path.endswith("/reject"):
            identity = self._identity(body=body, permission="diagnostics.view")
            if identity.get("role") != "administrator":
                raise PermissionError("administrator role is required for independent PCB evidence review.")
            record_id = self._as_int(path.split("/")[-2], "record_id")
            return 200, self.server.pcb_verification.reject(
                record_id, verifier=identity.get("actor", "administrator"),
                reason=body.get("reason"),
            )
        return None
