"""Evidence-preserving ingestion and annotation of technician thermal images.

This module deliberately does not infer temperatures from colour palettes or
claim radiometric support for ordinary screenshots/JPEG exports.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import math
import re
import struct
from typing import Any

MAX_THERMAL_IMAGE_BYTES = 700 * 1024
_ALLOWED = {
    "image/png": (".png", b"\x89PNG\r\n\x1a\n"),
    "image/jpeg": (".jpg", b"\xff\xd8\xff"),
    "image/webp": (".webp", b"RIFF"),
}
_HEX = re.compile(r"^[0-9a-f]{64}$")


class ThermalEvidenceError(ValueError):
    """Invalid, incomplete, or unsafe thermal evidence."""


def _dimensions(data: bytes, mime: str) -> tuple[int, int]:
    if mime == "image/png":
        if len(data) < 24 or data[12:16] != b"IHDR":
            raise ThermalEvidenceError("PNG header is incomplete.")
        return struct.unpack(">II", data[16:24])
    if mime == "image/webp":
        if len(data) < 30 or data[8:12] != b"WEBP":
            raise ThermalEvidenceError("WebP header is incomplete or invalid.")
        # Dimensions vary by WebP chunk type; avoid guessing when not safely parsed.
        return 0, 0
    # JPEG dimensions are not required for evidence integrity; parse SOF markers.
    offset = 2
    while offset + 4 <= len(data):
        if data[offset] != 0xFF:
            offset += 1
            continue
        marker = data[offset + 1]
        offset += 2
        if marker in (0xD8, 0xD9) or 0xD0 <= marker <= 0xD7:
            continue
        if offset + 2 > len(data):
            break
        size = int.from_bytes(data[offset:offset + 2], "big")
        if size < 2 or offset + size > len(data):
            break
        if marker in (0xC0, 0xC1, 0xC2, 0xC3, 0xC5, 0xC6, 0xC7, 0xC9, 0xCA, 0xCB, 0xCD, 0xCE, 0xCF):
            if size < 7:
                break
            height = int.from_bytes(data[offset + 3:offset + 5], "big")
            width = int.from_bytes(data[offset + 5:offset + 7], "big")
            return width, height
        offset += size
    return 0, 0


def ingest_thermal_image(payload: dict[str, Any]) -> dict[str, Any]:
    """Validate a real uploaded image and return a provenance-rich visual record."""
    if not isinstance(payload, dict):
        raise ThermalEvidenceError("Thermal evidence must be an object.")
    encoded = payload.get("image_base64")
    if not isinstance(encoded, str) or not encoded or len(encoded) > ((MAX_THERMAL_IMAGE_BYTES + 2) // 3) * 4 + 8:
        raise ThermalEvidenceError("A base64 image within the 700 KiB limit is required.")
    try:
        raw = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ThermalEvidenceError("Image data is not valid base64.") from exc
    if not raw or len(raw) > MAX_THERMAL_IMAGE_BYTES:
        raise ThermalEvidenceError("Thermal image is empty or exceeds the 700 KiB limit.")
    mime = payload.get("mime_type")
    if mime not in _ALLOWED or not raw.startswith(_ALLOWED[mime][1]):
        raise ThermalEvidenceError("Only correctly signed PNG, JPEG and WebP images are accepted.")
    if mime == "image/webp" and raw[8:12] != b"WEBP":
        raise ThermalEvidenceError("WebP signature is invalid.")
    width, height = _dimensions(raw, mime)
    if width > 12000 or height > 12000 or (width and height and width * height > 80_000_000):
        raise ThermalEvidenceError("Image dimensions exceed the permitted limit.")

    instrument = payload.get("instrument")
    if not isinstance(instrument, str) or not instrument.strip() or len(instrument) > 160:
        raise ThermalEvidenceError("Thermal camera or export source must be identified.")
    captured_at = payload.get("captured_at")
    if captured_at is not None and (not isinstance(captured_at, str) or len(captured_at) > 80):
        raise ThermalEvidenceError("Capture timestamp must be a short text value.")
    context = payload.get("capture_context", {})
    if not isinstance(context, dict):
        raise ThermalEvidenceError("Capture context must be an object.")
    safe_context = {}
    for key in ("emissivity", "reflected_temperature_c", "ambient_temperature_c", "distance_m", "humidity_percent"):
        value = context.get(key)
        if value is None:
            continue
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ThermalEvidenceError(f"{key} must be a finite numeric value.")
        safe_context[key] = float(value)
    annotations = payload.get("annotations", [])
    if not isinstance(annotations, list) or len(annotations) > 100:
        raise ThermalEvidenceError("At most 100 technician annotations are accepted.")
    checked = []
    for index, item in enumerate(annotations):
        if not isinstance(item, dict):
            raise ThermalEvidenceError("Each annotation must be an object.")
        x, y = item.get("x"), item.get("y")
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) or not 0 <= v <= 1 for v in (x, y)):
            raise ThermalEvidenceError("Annotation coordinates must be finite normalized values from 0 to 1.")
        label = item.get("label", "Technician observation")
        if not isinstance(label, str) or not label.strip() or len(label) > 120:
            raise ThermalEvidenceError("Annotation label must be 1–120 characters.")
        temperature = item.get("temperature_c")
        if temperature is not None and (isinstance(temperature, bool) or not isinstance(temperature, (int, float)) or not math.isfinite(temperature)):
            raise ThermalEvidenceError("Annotation temperature must be a finite numeric value.")
        checked.append({
            "id": index + 1, "x": round(float(x), 6), "y": round(float(y), 6),
            "label": label.strip(),
            "temperature_c": float(temperature) if temperature is not None else None,
            "temperature_source": "technician_supplied_external_readout" if temperature is not None else "not_recorded",
        })
    digest = hashlib.sha256(raw).hexdigest()
    return {
        "evidence_type": "thermal_image",
        "status": "accepted_visual_evidence",
        "sha256": digest,
        "mime_type": mime,
        "byte_length": len(raw),
        "dimensions": {"width": width or None, "height": height or None},
        "instrument": instrument.strip(),
        "captured_at": captured_at,
        "capture_context": safe_context,
        "annotations": checked,
        "thermal_data_mode": "visual_only",
        "temperature_extraction": "not_performed",
        "board_localisation": "unavailable_without_exact_verified_board_overlay",
        "limitations": [
            "The uploaded image is preserved as visual evidence only; palette colours are not converted into temperatures.",
            "Numeric annotation temperatures are technician-supplied and are not independently verified by this service.",
            "A hotspot is not proof of a failed component; compare with a known-good board and controlled capture conditions.",
            "No motherboard component marker is generated without an exact, independently verified PCB revision and aligned board overlay.",
            "This endpoint validates and fingerprints the image but does not persist the image bytes as a case attachment.",
        ],
    }


__all__ = ["ThermalEvidenceError", "ingest_thermal_image", "MAX_THERMAL_IMAGE_BYTES"]
