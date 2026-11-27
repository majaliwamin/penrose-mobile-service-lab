"""Structured, privacy-preserving log classification and correlation."""

import re
from collections import Counter
from datetime import datetime

from .models import LogEvent, LogSummary, evidence_ref
from .redaction import redact_text, snippet

MAX_STORED_EVENTS = 200

CATEGORY_PATTERNS = {
    "battery": r"battery|batterymanager",
    "charging": r"charging|charger|chargingservice|charging service|usb disconnect|usb pd|power supply",
    "thermal": r"thermal|overheat|throttl|temperature",
    "storage": r"sdcard|emmc|ufs|filesystem|storage|disk|i/o error|bad block",
    "kernel": r"kernel|panic|oops|segfault|watchdog",
    "app_crash": r"androidruntime|fatal exception|anr |crash|tombstone",
    "connectivity": r"wifi|bluetooth|telephony|modem|network|sim ",
    "camera": r"camera|camera2|cameraservice",
    "audio": r"audio|audioserver|mediaserver.*audio",
    "sensor": r"sensor|sensorservice|fingerprint",
    "usb": r"usb|adb|fastboot|accessory",
}

SEVERITY_PATTERNS = {
    "critical": r"fatal|panic|critical|emergency|watchdog|kernel bug",
    "error": r"\berror\b|exception|failed|failure|cannot|unable|denied",
    "warning": r"warn|slow|throttl|retry|timeout|stale",
}

CRITERIA = {
    "category": "Case-insensitive keyword match against documented diagnostic categories; first matching category wins.",
    "severity": "critical > error > warning > info using documented keyword sets; unmatched lines are info.",
    "timestamp": "ISO-8601, logcat MM-DD HH:MM:SS.mmm, or bracketed/kernel monotonic timestamps are normalised when present.",
    "correlation": "Redacted, digit-stripped category plus message prefix groups repeated events.",
    "privacy": "Every stored summary line is redacted before retention; raw lines are discarded.",
}

_TS_PATTERNS = [
    re.compile(r"(?P<stamp>\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?)"),
    re.compile(r"(?P<stamp>\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d{3})"),
    re.compile(r"\[\s*(?P<stamp>\d+\.\d+)\s*\]"),
]


def normalise_timestamp(line):
    """Return a ISO-like timestamp when a supported format is present."""
    for pattern in _TS_PATTERNS:
        match = pattern.search(line)
        if not match:
            continue
        stamp = match.group("stamp")
        if re.fullmatch(r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:?\d{2})?", stamp):
            try:
                parsed = datetime.fromisoformat(stamp)
                return parsed.isoformat()
            except ValueError:
                return stamp
        if re.fullmatch(r"\d{2}-\d{2}\s+\d{2}:\d{2}:\d{2}\.\d{3}", stamp):
            return "logcat:" + stamp
        return "monotonic:" + stamp
    return None


def classify(line):
    """Return (category, severity) using documented keyword rules."""
    lowered = line.lower()
    category = "other"
    for name, pattern in CATEGORY_PATTERNS.items():
        if re.search(pattern, lowered):
            category = name
            break
    severity = "info"
    for name, pattern in SEVERITY_PATTERNS.items():
        if re.search(pattern, lowered):
            severity = name
            break
    return category, severity


def _correlation_key(category, redacted_line):
    text = re.sub(r"\d+", "#", redacted_line)
    text = re.sub(r"\s+", " ", text).strip().lower()
    words = text.split(" ")[:8]
    return category + "|" + " ".join(words)


def analyse_logs(lines, thresholds, source="logcat"):
    """Analyse accessible log excerpts after redaction, without retaining raw lines."""
    events = []
    category_counts = Counter()
    severity_counts = Counter()
    key_counts = Counter()
    key_examples = {}
    redacted_lines = []
    for raw_line in lines or []:
        if not str(raw_line).strip():
            continue
        redacted = redact_text(raw_line)
        redacted_lines.append(redacted)
        category, severity = classify(redacted)
        category_counts[category] += 1
        severity_counts[severity] += 1
        summary = snippet(redacted)
        key = _correlation_key(category, summary)
        key_counts[key] += 1
        key_examples.setdefault(key, summary)
        timestamp = normalise_timestamp(str(raw_line))
        events.append(LogEvent(
            timestamp=timestamp,
            category=category,
            severity=severity,
            summary=summary,
            correlation_key=key,
            source=source,
            evidence_ref=evidence_ref(source, redacted),
        ))

    repeated = [
        {
            "correlation_key": key,
            "count": count,
            "summary": key_examples[key],
            "threshold": thresholds.log_repeat_warning_count,
            "exceeds_threshold": count >= thresholds.log_repeat_warning_count,
        }
        for key, count in key_counts.most_common()
        if count >= 2
    ]
    return LogSummary(
        source=source,
        line_count=len(lines or []),
        redacted_line_count=len(redacted_lines),
        categories=dict(category_counts),
        severities=dict(severity_counts),
        repeated_events=repeated[:50],
        events=events[:MAX_STORED_EVENTS],
        criteria=CRITERIA,
    )


__all__ = [
    "CATEGORY_PATTERNS",
    "CRITERIA",
    "MAX_STORED_EVENTS",
    "SEVERITY_PATTERNS",
    "analyse_logs",
    "classify",
    "normalise_timestamp",
]
