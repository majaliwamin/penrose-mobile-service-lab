"""Evidence storage for the remote workstation.

Screenshots and recordings are genuine device artefacts. Each one is written
with a SHA-256 integrity digest and a JSON sidecar that records the observation,
source, timestamp, confidence and the fact that a screen observation is not a
hardware diagnosis.
"""

from __future__ import annotations

import hashlib
import json
import re
import secrets
from datetime import UTC, datetime
from pathlib import Path

EVIDENCE_ID = re.compile(r"^ev-\d{8}T\d{6}Z-[a-f0-9]{8}$")
CASE_REFERENCE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


class EvidenceError(ValueError):
    """Evidence cannot be stored or found safely."""


def timestamp() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


def new_evidence_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    return f"ev-{stamp}-{secrets.token_hex(4)}"


def validate_case_reference(value):
    if value in (None, ""):
        return None
    text = str(value).strip()
    if not CASE_REFERENCE.match(text):
        raise EvidenceError(
            "case reference must be 1-64 characters of letters, digits, dot, "
            "underscore or hyphen"
        )
    return text


class EvidenceStore:
    def __init__(self, root):
        self.root = Path(root)

    def _dir(self, session_id):
        safe = re.sub(r"[^A-Za-z0-9_.-]", "_", str(session_id or "unassigned"))[:80]
        path = self.root / safe
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, *, session_id, data, kind, media_type, extension,
             device, actor, source, capture_method, case_reference=None,
             duration_seconds=None, stream_active=None,
             diagnostic_session_id=None, extra=None):
        if kind not in {"screenshot", "recording"}:
            raise EvidenceError("evidence kind must be screenshot or recording")
        if not isinstance(data, (bytes, bytearray)) or not data:
            raise EvidenceError("evidence payload is empty")
        session_dir = self._dir(session_id)
        evidence_id = new_evidence_id()
        target = session_dir / f"{evidence_id}.{extension}"
        digest = hashlib.sha256(bytes(data)).hexdigest()
        target.write_bytes(bytes(data))
        captured = timestamp()
        metadata = {
            "evidence_id": evidence_id,
            "kind": kind,
            "media_type": media_type,
            "file": target.name,
            "size_bytes": len(data),
            "sha256": digest,
            "captured_at": captured,
            "duration_seconds": duration_seconds,
            "source": source,
            "capture_method": capture_method,
            "stream_active": stream_active,
            "session_id": session_id,
            "device": dict(device or {}),
            "operator": actor,
            "case_reference": case_reference,
            "diagnostic_session_id": diagnostic_session_id,
            "evidence_contract": {
                "observation": (
                    "captured device screen content" if kind == "screenshot"
                    else "captured device screen recording"
                ),
                "confidence": "observed",
                "reason": "technician-initiated capture from the connected device",
                "diagnostic_status": "not_a_hardware_diagnosis",
                "limitations": [
                    "A screen observation is not proof of a hardware fault.",
                    "Secure windows and protected applications may appear black.",
                    ("Stream pixels are advisory; independent physical checks are "
                    "required before any component conclusion."),
                ],
            },
        }
        if extra:
            metadata.update(extra)
        sidecar = session_dir / f"{evidence_id}.json"
        temp = sidecar.with_suffix(".json.tmp")
        temp.write_text(json.dumps(metadata, indent=2, sort_keys=True), encoding="utf-8")
        temp.replace(sidecar)
        return self.public(metadata)

    def public(self, metadata):
        session_id = str(metadata.get("session_id") or "")
        return {
            **metadata,
            "path": str(self._dir(session_id) / str(metadata.get("file"))),
            "sha256": metadata.get("sha256"),
        }

    def list(self, *, session_id=None, limit=100):
        root = self.root
        if not root.exists():
            return []
        candidates = []
        if session_id:
            directory = self._dir(session_id)
            candidates = list(directory.glob("*.json"))
        else:
            candidates = list(root.glob("*/*.json"))
        rows = []
        for path in sorted(candidates, reverse=True)[: max(1, min(limit, 500))]:
            try:
                rows.append(self.public(
                    json.loads(path.read_text(encoding="utf-8"))
                ))
            except (OSError, ValueError):
                continue
        rows.sort(key=lambda item: str(item.get("captured_at") or ""), reverse=True)
        return rows

    def get(self, evidence_id):
        if not EVIDENCE_ID.match(str(evidence_id or "")):
            raise EvidenceError("evidence id is not valid")
        for path in self.root.glob(f"*/{evidence_id}.json"):
            try:
                return self.public(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as exc:
                raise EvidenceError("evidence metadata is unreadable") from exc
        raise EvidenceError("evidence record was not found")

    def file_for(self, evidence_id):
        record = self.get(evidence_id)
        path = Path(record["path"])
        if not path.is_file():
            raise EvidenceError("evidence file is missing")
        return path, record


__all__ = [
    "CASE_REFERENCE",
    "EvidenceError",
    "EvidenceStore",
    "new_evidence_id",
    "timestamp",
    "validate_case_reference",
]
