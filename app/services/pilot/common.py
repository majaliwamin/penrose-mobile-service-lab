"""Shared policy helpers for Phase 14 pilot and release-candidate services.

Phase 14 stores only redacted text, references and SHA-256 digests. It never
issues device commands, performs carrier/IMEI lookups or sends telemetry.
"""

import hashlib
import json
import os
import re
import subprocess
from datetime import UTC, datetime
from pathlib import Path

from app import __version__
from app.core.config import data_dir
from app.services.quality.redaction_service import (
    redact_export_text,
    redact_structure,
    safe_text,
)

EVIDENCE_STATUSES = ("pass", "fail", "warning", "blocked", "not_run", "unavailable")
SIGNOFF_STATUSES = (
    "draft", "in_progress", "blocked", "passed", "passed_with_warnings", "failed",
)
BLOCKER_STATUSES = ("open", "resolved", "waived")
FEEDBACK_RATINGS = ("helpful", "not_helpful", "relevant", "defect")
FEEDBACK_SEVERITIES = ("low", "medium", "high", "critical")
DISPOSITIONS = ("incorporated", "deferred", "rejected", "needs_followup")
EXPORT_FORMATS = ("html", "pdf", "json", "csv")

PROJECT_ROOT = Path(__file__).resolve().parents[3]
PRIVACY_NOTE = (
    "Phase 14 stores redacted notes, references and SHA-256 digests only. "
    "No passwords, tokens, pairing codes, IMEI, carrier or location data, raw "
    "device output, external telemetry or device-modifying commands are collected."
)

_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


def now_iso():
    return datetime.now(UTC).isoformat()


def identity_context(identity):
    if isinstance(identity, dict):
        return str(identity.get("actor") or "local-user"), str(identity.get("role") or "system")
    return "local-user", str(identity or "system")


def require_choice(value, choices, label):
    text = str(value or "").strip()
    if text not in choices:
        raise ValueError(f"{label} must be one of: {', '.join(choices)}")
    return text


def require_text(value, label, limit=240):
    text = str(value or "").strip()
    if not text:
        raise ValueError(f"{label} is required")
    return safe_text(text, limit=limit)


def redact(value, limit=240):
    return safe_text(value, limit=limit) if value is not None else ""


def redact_long(value):
    return redact_export_text(value or "")


def redact_json(value):
    return redact_structure(value or {})


def sha256_bytes(payload):
    return hashlib.sha256(payload).hexdigest()


def sha256_text(payload):
    return sha256_bytes(str(payload).encode("utf-8"))


def sha256_file(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def valid_sha256(value):
    return bool(_SHA256_RE.match(str(value or "").strip().lower()))


def canonical_json(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def artifact_dir(*parts):
    target = data_dir().joinpath(*[str(part) for part in parts])
    target.mkdir(parents=True, exist_ok=True)
    return target


def build_identity():
    """Return version/build/commit metadata using only local evidence."""
    commit = "unavailable"
    commit_source = "unavailable"
    commit_reason = "No local Git checkout was available."
    git_dir = PROJECT_ROOT / ".git"
    if git_dir.exists():
        try:
            completed = subprocess.run(
                ["git", "rev-parse", "--short", "HEAD"],
                cwd=PROJECT_ROOT, capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            commit_reason = f"Git commit could not be read: {type(exc).__name__}."
        else:
            if completed.returncode == 0 and completed.stdout.strip():
                commit = completed.stdout.strip()
                commit_source = "git"
                commit_reason = "Read with local read-only `git rev-parse --short HEAD`."
            else:
                commit_reason = "Git is present but no commit hash was returned."
    return {
        "app_version": __version__,
        "release_candidate": __version__,
        "build_id": os.environ.get("PENROSE_BUILD_ID") or "local-source",
        "commit_hash": commit,
        "commit_source": commit_source,
        "commit_reason": commit_reason,
    }


def gate(name, status, detail, evidence_ref=""):
    if status not in EVIDENCE_STATUSES:
        raise ValueError(f"unsupported evidence status: {status}")
    return {
        "name": name,
        "status": status,
        "detail": redact(detail, 600),
        "evidence_ref": redact(evidence_ref, 240),
    }


__all__ = [
    "BLOCKER_STATUSES", "DISPOSITIONS", "EVIDENCE_STATUSES", "EXPORT_FORMATS",
    "FEEDBACK_RATINGS", "FEEDBACK_SEVERITIES", "PRIVACY_NOTE", "PROJECT_ROOT",
    "SIGNOFF_STATUSES", "artifact_dir", "build_identity", "canonical_json", "gate",
    "identity_context", "now_iso", "redact", "redact_json", "redact_long",
    "require_choice", "require_text", "sha256_bytes", "sha256_file",
    "sha256_text", "valid_sha256",
]
