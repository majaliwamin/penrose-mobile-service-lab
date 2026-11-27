"""Shared redaction policy for Phase 10 QA, case and compliance outputs."""

from app.services.diagnostics.redaction import (
    REDACTION_RULES,
    mask_identifier,
    redact_text,
    redact_value,
    snippet,
)

PHASE10_REDACTION_RULES = {
    **REDACTION_RULES,
    "qa_notes": "Reviewer notes, override justifications and defect reasons are redacted before storage.",
    "case_previews": "Case previews expose only device identity, category, outcomes and bounded redacted notes.",
    "exports": "Compliance exports require explicit redaction acknowledgement and include this privacy note.",
    "append_only": "Corrections are appended as annotations; historical audit records are never rewritten.",
}

PREVIEW_KEYS = (
    "id", "repair_record_id", "reference", "manufacturer", "model", "codename",
    "category", "status", "verification_outcome", "qa_outcome", "created_at",
    "score", "rating", "actor",
)


def safe_text(value, limit=240):
    """Return a redacted, bounded string suitable for persistence or display."""
    return snippet(value, limit=limit)


def redact_export_text(value):
    """Return a redacted string without evidence truncation for export bodies."""
    return redact_text(value)


def redact_structure(value):
    """Recursively redact strings in a JSON-like structure."""
    return redact_value(value)


def safe_preview(data):
    """Build a minimal, redacted preview from a mapping-like record."""
    source = dict(data or {})
    preview = {}
    for key in PREVIEW_KEYS:
        value = source.get(key)
        if value is None:
            continue
        preview[key] = safe_text(value) if isinstance(value, str) else value
    for key in ("reason", "notes", "justification", "corrective_action", "preview"):
        value = source.get(key)
        if value:
            preview[key] = safe_text(value)
    return preview


def export_privacy_note():
    """Return the complete privacy note embedded in every Phase 10 export."""
    return " ".join(PHASE10_REDACTION_RULES.values())


def safe_identifier(value):
    """Mask any identifier that must be shown for correlation."""
    return mask_identifier(value)


__all__ = [
    "PHASE10_REDACTION_RULES",
    "export_privacy_note",
    "redact_export_text",
    "redact_structure",
    "safe_identifier",
    "safe_preview",
    "safe_text",
]
