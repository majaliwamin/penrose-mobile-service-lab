"""Backward-compatible import for the shared redaction helpers.

Redaction is not diagnostics-specific: audit, security, repair and registration
all depend on it. The implementation now lives in :mod:`app.core.redaction` so
those layers do not have to import a diagnostics service. This module remains a
thin re-export for older callers and external scripts.
"""

from app.core.redaction import (
    MAX_EVIDENCE_CHARS,
    REDACTION_RULES,
    mask_identifier,
    redact_lines,
    redact_text,
    redact_value,
    snippet,
)

__all__ = [
    "MAX_EVIDENCE_CHARS",
    "REDACTION_RULES",
    "mask_identifier",
    "redact_lines",
    "redact_text",
    "redact_value",
    "snippet",
]
