"""Auditable, fail-closed physical PCB revision evidence workflow.

A submitted photograph is evidence for human review, never automatic device identity.
Only a different authorised administrator may approve it against an authoritative source.
"""
from __future__ import annotations

import base64
import hashlib
import re
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

MAX_PHOTO_BYTES = 512 * 1024
_ALLOWED_IMAGES = {
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/webp": (b"RIFF",),
}
_HEX = re.compile(r"^[0-9a-f]{64}$")


class PCBVerificationError(ValueError):
    """Raised when physical PCB evidence is incomplete or unsafe."""


def _utc_now() -> str:
    return datetime.now(UTC).isoformat()


def _required_text(value: Any, field: str, limit: int = 240) -> str:
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit:
        raise PCBVerificationError(f"{field} must be a non-empty string of at most {limit} characters.")
    return value.strip()


def _https_url(value: Any, field: str) -> str:
    url = _required_text(value, field, 1000)
    parsed = urlparse(url)
    if parsed.scheme != "https" or not parsed.netloc or parsed.username or parsed.password:
        raise PCBVerificationError(f"{field} must be a valid HTTPS reference.")
    return url


class PhysicalPCBVerificationService:
    """Persist technician evidence and independent approval in the application DB."""

    def __init__(self, db_path: str | Path | None):
        self.db_path = Path(db_path) if db_path else Path("data/penrose.sqlite3")
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self):
        connection = sqlite3.connect(str(self.db_path), timeout=10)
        connection.row_factory = sqlite3.Row
        return connection

    def _initialize(self):
        with self._connect() as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS physical_pcb_verifications (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_ref TEXT NOT NULL,
                    manufacturer TEXT NOT NULL,
                    model TEXT NOT NULL,
                    variant TEXT NOT NULL,
                    board_revision TEXT NOT NULL,
                    pcb_marking TEXT NOT NULL,
                    source_url TEXT NOT NULL,
                    source_title TEXT NOT NULL,
                    image_mime TEXT NOT NULL,
                    image_sha256 TEXT NOT NULL,
                    image_blob BLOB NOT NULL,
                    technician TEXT NOT NULL,
                    verifier TEXT,
                    verification_reference TEXT,
                    verification_notes TEXT,
                    status TEXT NOT NULL CHECK(status IN ('pending', 'approved', 'rejected')),
                    created_at TEXT NOT NULL,
                    reviewed_at TEXT
                )
                """
            )
            db.execute(
                "CREATE INDEX IF NOT EXISTS idx_pcb_verification_status "
                "ON physical_pcb_verifications(status, created_at)"
            )

    @staticmethod
    def device_reference(device_id: str) -> str:
        """Return a non-reversible opaque reference; never expose raw device identifiers."""
        return hashlib.sha256(device_id.encode("utf-8")).hexdigest()[:32]

    def submit(self, payload: dict[str, Any], *, actor: str,
               detected_identity: dict[str, str]) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise PCBVerificationError("A JSON evidence object is required.")
        device_ref = _required_text(payload.get("device_ref"), "device_ref", 64)
        if not _HEX.fullmatch(device_ref) and not re.fullmatch(r"[0-9a-f]{32}", device_ref):
            raise PCBVerificationError("device_ref is invalid.")
        identity = {}
        for field in ("manufacturer", "model", "variant"):
            supplied = _required_text(payload.get(field), field)
            detected = detected_identity.get(field)
            if not detected or supplied.casefold() != detected.casefold():
                raise PCBVerificationError(
                    f"{field} must exactly match the currently detected connected device."
                )
            identity[field] = supplied
        board_revision = _required_text(payload.get("board_revision"), "board_revision", 120)
        pcb_marking = _required_text(payload.get("pcb_marking"), "pcb_marking", 500)
        source_url = _https_url(payload.get("source_url"), "source_url")
        source_title = _required_text(payload.get("source_title"), "source_title", 300)

        encoded = payload.get("image_base64")
        if not isinstance(encoded, str) or len(encoded) > (MAX_PHOTO_BYTES * 4 // 3 + 16):
            raise PCBVerificationError("A PCB evidence photograph up to 512 KiB is required.")
        try:
            image = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError) as exc:
            raise PCBVerificationError("The evidence photograph is not valid base64.") from exc
        if not image or len(image) > MAX_PHOTO_BYTES:
            raise PCBVerificationError("The evidence photograph must be between 1 byte and 512 KiB.")
        mime = next(
            (kind for kind, signatures in _ALLOWED_IMAGES.items()
             if any(image.startswith(signature) for signature in signatures)),
            None,
        )
        if mime is None or (mime == "image/webp" and image[8:12] != b"WEBP"):
            raise PCBVerificationError("Only valid JPEG, PNG or WebP evidence photographs are accepted.")
        digest = hashlib.sha256(image).hexdigest()
        created_at = _utc_now()
        with self._connect() as db:
            cursor = db.execute(
                """
                INSERT INTO physical_pcb_verifications (
                    device_ref, manufacturer, model, variant, board_revision,
                    pcb_marking, source_url, source_title, image_mime, image_sha256,
                    image_blob, technician, status, created_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending', ?)
                """,
                (
                    device_ref, identity["manufacturer"], identity["model"],
                    identity["variant"], board_revision, pcb_marking, source_url,
                    source_title, mime, digest, image, _required_text(actor, "actor", 160),
                    created_at,
                ),
            )
            record_id = cursor.lastrowid
        return self.get(record_id)

    def approve(self, record_id: int, *, verifier: str, confirm: bool,
                verification_reference: str, verification_notes: str) -> dict[str, Any]:
        if confirm is not True:
            raise PCBVerificationError("Explicit independent verification confirmation is required.")
        verifier = _required_text(verifier, "verifier", 160)
        reference = _https_url(verification_reference, "verification_reference")
        notes = _required_text(verification_notes, "verification_notes", 2000)
        if len(notes) < 20:
            raise PCBVerificationError("Independent verification notes must contain at least 20 characters.")
        with self._connect() as db:
            row = db.execute(
                "SELECT technician, status FROM physical_pcb_verifications WHERE id = ?",
                (record_id,),
            ).fetchone()
            if row is None:
                raise PCBVerificationError("PCB evidence record was not found.")
            if row["status"] != "pending":
                raise PCBVerificationError("Only pending PCB evidence can be reviewed.")
            if row["technician"].casefold() == verifier.casefold():
                raise PCBVerificationError("The submitting technician cannot approve their own evidence.")
            db.execute(
                """
                UPDATE physical_pcb_verifications
                SET status='approved', verifier=?, verification_reference=?,
                    verification_notes=?, reviewed_at=?
                WHERE id=? AND status='pending'
                """,
                (verifier, reference, notes, _utc_now(), record_id),
            )
        return self.get(record_id)

    def reject(self, record_id: int, *, verifier: str, reason: str) -> dict[str, Any]:
        verifier = _required_text(verifier, "verifier", 160)
        reason = _required_text(reason, "reason", 1000)
        with self._connect() as db:
            row = db.execute(
                "SELECT technician, status FROM physical_pcb_verifications WHERE id = ?",
                (record_id,),
            ).fetchone()
            if row is None or row["status"] != "pending":
                raise PCBVerificationError("Only an existing pending record can be rejected.")
            if row["technician"].casefold() == verifier.casefold():
                raise PCBVerificationError("The submitting technician cannot review their own evidence.")
            db.execute(
                """
                UPDATE physical_pcb_verifications
                SET status='rejected', verifier=?, verification_notes=?, reviewed_at=?
                WHERE id=? AND status='pending'
                """,
                (verifier, reason, _utc_now(), record_id),
            )
        return self.get(record_id)

    def get(self, record_id: int) -> dict[str, Any]:
        with self._connect() as db:
            row = db.execute(
                "SELECT * FROM physical_pcb_verifications WHERE id=?", (record_id,)
            ).fetchone()
        if row is None:
            raise PCBVerificationError("PCB evidence record was not found.")
        result = dict(row)
        result.pop("image_blob", None)
        result["photo_stored"] = True
        return result

    def list_records(self, *, status: str | None = None, limit: int = 100) -> list[dict[str, Any]]:
        if status is not None and status not in {"pending", "approved", "rejected"}:
            raise PCBVerificationError("status must be pending, approved or rejected.")
        limit = max(1, min(int(limit), 200))
        query = "SELECT id FROM physical_pcb_verifications"
        params: tuple[Any, ...] = ()
        if status:
            query += " WHERE status=?"
            params = (status,)
        query += " ORDER BY created_at DESC LIMIT ?"
        params += (limit,)
        with self._connect() as db:
            ids = [row["id"] for row in db.execute(query, params).fetchall()]
        return [self.get(record_id) for record_id in ids]

    def approved_revision_for_device(
        self, device_ref: str, *, manufacturer: str, model: str, variant: str
    ) -> dict[str, Any] | None:
        """Return one unambiguous, independently approved physical PCB revision.

        Evidence is bound to the opaque reference of the currently connected
        device and its exact detected manufacturer/model/variant. Conflicting
        approved revisions or markings fail closed instead of selecting one.
        """
        if not isinstance(device_ref, str) or not re.fullmatch(r"[0-9a-f]{32}", device_ref):
            raise PCBVerificationError("device_ref is invalid.")
        identity = {
            "manufacturer": _required_text(manufacturer, "manufacturer").casefold(),
            "model": _required_text(model, "model").casefold(),
            "variant": _required_text(variant, "variant").casefold(),
        }
        with self._connect() as db:
            rows = db.execute(
                """
                SELECT id, board_revision, pcb_marking, source_url, source_title,
                       verification_reference, image_sha256, verifier, reviewed_at
                FROM physical_pcb_verifications
                WHERE device_ref=? AND status='approved'
                  AND lower(manufacturer)=? AND lower(model)=? AND lower(variant)=?
                ORDER BY reviewed_at DESC, id DESC
                """,
                (device_ref, identity["manufacturer"], identity["model"], identity["variant"]),
            ).fetchall()
        if not rows:
            return None
        revisions = {str(row["board_revision"]).strip().casefold() for row in rows}
        markings = {str(row["pcb_marking"]).strip().casefold() for row in rows}
        if len(revisions) != 1 or len(markings) != 1:
            return None
        row = rows[0]
        return {
            "status": "verified",
            "board_revision": row["board_revision"],
            "pcb_marking": row["pcb_marking"],
            "source_url": row["source_url"],
            "source_title": row["source_title"],
            "image_sha256": row["image_sha256"],
            "verification_reference": row["verification_reference"],
            "verifier": row["verifier"],
            "reviewed_at": row["reviewed_at"],
            "evidence_id": row["id"],
        }

    def evidence_image(self, record_id: int) -> dict[str, str]:
        with self._connect() as db:
            row = db.execute(
                "SELECT image_mime, image_sha256, image_blob FROM physical_pcb_verifications WHERE id=?",
                (record_id,),
            ).fetchone()
        if row is None:
            raise PCBVerificationError("PCB evidence record was not found.")
        return {
            "mime_type": row["image_mime"],
            "sha256": row["image_sha256"],
            "image_base64": base64.b64encode(row["image_blob"]).decode("ascii"),
        }


__all__ = ["PCBVerificationError", "PhysicalPCBVerificationService"]
