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
                    "verified_board_image_available": False,
                },
                "safety": {
                    "exact_board_revision_required": True,
                    "unverified_images_hidden": True,
                    "generated_images": False,
                    "guessed_coordinates": False,
                },
            }
        if path == "/api/hardware/board-image":
            self._identity(query=query, permission="diagnostics.view")
            # Browser-selected catalogue entries are not proof of the connected phone.
            # Until server-side detection exposes an exact physical PCB revision,
            # never serve an image, even when a curated asset exists.
            raise APIError(
                409,
                "Visual localisation unavailable - exact physical board revision has not been verified by device detection.",
            )
        return None

    def _post_hardware(self, path, body):
        if path == "/api/hardware/verification":
            identity = self._identity(body=body, permission="diagnostics.view")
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
            return 201, self.server.pcb_verification.submit(
                body, actor=identity.get("actor", "local-user"),
                detected_identity=match[1],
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
