"""Privacy-preserving redaction applied before persistence or display.

Rules are intentionally conservative: logs are kept only as short, redacted
summaries. The original line is never written to the diagnostic database.
"""

import hashlib
import re

MAX_EVIDENCE_CHARS = 240

_PATTERNS = [
    (re.compile(r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"), "[EMAIL_REDACTED]"),
    (re.compile(r"\b(?:\+?\d[\d(). -]{7,}\d)\b"), "[PHONE_REDACTED]"),
    (
        re.compile(
            r"\b(?:bearer\s+[\w.-]{8,}|(?:token|access_token|refresh_token|api[_-]?key|password|passwd|secret|cookie|session(?:id)?|authorization)\s*[=:]\s*[^\s,;]+)",
            re.IGNORECASE,
        ),
        "[SECRET_REDACTED]",
    ),
    (
        re.compile(
            r"\b(?:account(?:_id)?|subscriber(?:_id)?|imsi|iccid|imei|meid|user(?:name|id)?)\s*[=:]\s*[\w.-]{4,}",
            re.IGNORECASE,
        ),
        "[ACCOUNT_REDACTED]",
    ),
    (re.compile(r"\b-?\d{1,3}\.\d{5,}\s*,\s*-?\d{1,3}\.\d{5,}\b"), "[LOCATION_REDACTED]"),
    (
        re.compile(
            r"\b(?:sms|mms|message|whatsapp|telegram|signal)\s*(?:body|text|content)?\s*[=:]\s*[^\n\r]{1,}",
            re.IGNORECASE,
        ),
        "[MESSAGE_CONTENT_REDACTED]",
    ),
    (re.compile(r"\b(?:[0-9a-f]{2}:){5}[0-9a-f]{2}\b", re.IGNORECASE), "[MAC_REDACTED]"),
]


def redact_text(value):
    """Redact sensitive identifiers and message content from arbitrary text."""
    if value is None:
        return ""
    text = str(value)
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    # Query strings often carry tokens or account identifiers.
    text = re.sub(r"([?&][^=\s]+)=[^&\s]+", r"\1=[QUERY_REDACTED]", text)
    return text


def redact_lines(lines):
    """Return a bounded, redacted list of log lines."""
    return [redact_text(line) for line in (lines or []) if str(line).strip()]


def snippet(value, limit=MAX_EVIDENCE_CHARS):
    """Return a short redacted evidence snippet."""
    text = redact_text(value)
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def redact_value(value):
    """Recursively redact strings inside a JSON-like structure."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, dict):
        return {str(key): redact_value(item) for key, item in value.items()}
    return value


def mask_identifier(value, keep=4):
    """Mask a device or repair identifier while retaining a correlation hash."""
    if value is None:
        return ""
    text = str(value).strip()
    if not text:
        return ""
    digest = hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:8]
    suffix = text[-keep:] if len(text) > keep else text
    return f"***{suffix} (id:{digest})"


REDACTION_RULES = {
    "email": "Email addresses replaced with [EMAIL_REDACTED].",
    "phone": "Phone-number-like sequences replaced with [PHONE_REDACTED].",
    "secrets": "Bearer tokens, cookies, passwords and API keys replaced with [SECRET_REDACTED].",
    "accounts": "Account, IMSI, ICCID, IMEI and user identifiers replaced with [ACCOUNT_REDACTED].",
    "location": "Coordinate pairs replaced with [LOCATION_REDACTED]; no location history is collected.",
    "messages": "Message bodies replaced with [MESSAGE_CONTENT_REDACTED]; private communications are never retained.",
    "network": "MAC addresses and URL query values are redacted.",
    "retention": "Only bounded redacted diagnostic summaries are persisted; raw logs are discarded from reports and storage.",
}


__all__ = [
    "MAX_EVIDENCE_CHARS",
    "REDACTION_RULES",
    "mask_identifier",
    "redact_lines",
    "redact_text",
    "redact_value",
    "snippet",
]
