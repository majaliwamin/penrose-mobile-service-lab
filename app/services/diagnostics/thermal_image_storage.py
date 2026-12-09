"""Durable, integrity-checked storage for technician thermal image evidence."""
from __future__ import annotations
import base64, hashlib, json, os, re, threading, uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from .thermal_image_evidence import MAX_THERMAL_IMAGE_BYTES, ThermalEvidenceError, ingest_thermal_image

_LOCK = threading.RLock()
_CASE_REF = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,99}$")
_EXTENSIONS = {"image/png": ".png", "image/jpeg": ".jpg", "image/webp": ".webp"}

def _root(storage_root):
    if storage_root is None:
        from app.core.config import data_dir
        base = data_dir()
    else:
        base = Path(storage_root).expanduser()
    target = (base / "thermal-evidence").resolve()
    target.mkdir(parents=True, exist_ok=True)
    return target

def _safe_id(value):
    try:
        parsed = uuid.UUID(str(value))
    except (TypeError, ValueError, AttributeError) as exc:
        raise ThermalEvidenceError("Thermal evidence ID is invalid.") from exc
    if str(parsed) != str(value).lower():
        raise ThermalEvidenceError("Thermal evidence ID is invalid.")
    return str(parsed)

def store_thermal_image(payload: dict[str, Any], storage_root=None):
    if not isinstance(payload, dict):
        raise ThermalEvidenceError("Thermal evidence must be an object.")
    case_reference = payload.get("case_reference")
    if not isinstance(case_reference, str) or not _CASE_REF.fullmatch(case_reference.strip()):
        raise ThermalEvidenceError("A case reference (1–100 letters, numbers, dots, underscores, slashes or hyphens) is required.")
    evidence = ingest_thermal_image(payload)
    raw = base64.b64decode(payload["image_base64"], validate=True)
    evidence_id = str(uuid.uuid4())
    created_at = datetime.now(timezone.utc).isoformat()
    image_path = _root(storage_root) / (evidence_id + _EXTENSIONS[evidence["mime_type"]])
    record_path = _root(storage_root) / (evidence_id + ".json")
    record = {**evidence, "evidence_id": evidence_id, "case_reference": case_reference.strip(),
              "created_at": created_at, "image_filename": image_path.name, "storage_status": "persisted"}
    root = image_path.parent
    with _LOCK:
        image_tmp, record_tmp = root / (evidence_id + ".image.tmp"), root / (evidence_id + ".json.tmp")
        try:
            image_tmp.write_bytes(raw)
            record_tmp.write_text(json.dumps(record, ensure_ascii=False, indent=2), encoding="utf-8")
            os.replace(image_tmp, image_path)
            os.replace(record_tmp, record_path)
        except OSError as exc:
            for candidate in (image_tmp, record_tmp, image_path, record_path):
                try: candidate.unlink(missing_ok=True)
                except OSError: pass
            raise ThermalEvidenceError("Thermal evidence could not be saved to persistent storage.") from exc
    return {k:v for k,v in record.items() if k != "image_filename"}

def list_thermal_images(storage_root=None, *, case_reference=None, limit=50):
    if isinstance(limit, bool) or not isinstance(limit, int) or not 1 <= limit <= 100:
        raise ThermalEvidenceError("Limit must be an integer from 1 to 100.")
    if case_reference is not None:
        if not isinstance(case_reference, str) or not _CASE_REF.fullmatch(case_reference.strip()):
            raise ThermalEvidenceError("Case reference is invalid.")
        case_reference = case_reference.strip().casefold()
    root = _root(storage_root)
    records = []
    with _LOCK:
        for path in root.glob("*.json"):
            try: record = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError): continue
            if not isinstance(record, dict): continue
            if case_reference and str(record.get("case_reference", "")).casefold() != case_reference: continue
            records.append(record)
    records.sort(key=lambda item: str(item.get("created_at", "")), reverse=True)
    fields = ("evidence_id", "case_reference", "created_at", "captured_at", "instrument",
              "mime_type", "byte_length", "dimensions", "sha256", "annotations",
              "thermal_data_mode", "temperature_extraction", "board_localisation")
    return {"count": min(len(records), limit), "items": [{k:r.get(k) for k in fields} for r in records[:limit]],
            "storage": "persistent_local_app_data"}

def read_thermal_image(evidence_id, storage_root=None):
    safe_id = _safe_id(evidence_id)
    root = _root(storage_root)
    try: record = json.loads((root / (safe_id + ".json")).read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ThermalEvidenceError("Thermal evidence record was not found or is unreadable.") from exc
    filename = record.get("image_filename")
    if filename not in {safe_id + ext for ext in _EXTENSIONS.values()}:
        raise ThermalEvidenceError("Stored thermal image path is invalid.")
    image_path = root / filename
    try:
        if image_path.is_symlink() or image_path.resolve().parent != root:
            raise ThermalEvidenceError("Stored thermal image path is not permitted.")
        raw = image_path.read_bytes()
    except OSError as exc:
        raise ThermalEvidenceError("Stored thermal image is unavailable.") from exc
    if not raw or len(raw) > MAX_THERMAL_IMAGE_BYTES:
        raise ThermalEvidenceError("Stored thermal image size is invalid.")
    digest = hashlib.sha256(raw).hexdigest()
    if digest != record.get("sha256"):
        raise ThermalEvidenceError("Stored thermal image checksum does not match its evidence record.")
    from .thermal_image_evidence import _ALLOWED
    mime = record.get("mime_type")
    if mime not in _ALLOWED or not raw.startswith(_ALLOWED[mime][1]):
        raise ThermalEvidenceError("Stored thermal image format does not match its evidence record.")
    if mime == "image/webp" and raw[8:12] != b"WEBP":
        raise ThermalEvidenceError("Stored WebP image signature is invalid.")
    return {"evidence": {k:v for k,v in record.items() if k != "image_filename"},
            "image_base64": base64.b64encode(raw).decode("ascii")}

__all__ = ["store_thermal_image", "list_thermal_images", "read_thermal_image"]
