"""Structured, evidence-backed value objects used by Phase 8 diagnostics."""

import hashlib
import json
from dataclasses import asdict, dataclass, field
from datetime import UTC, datetime
from typing import Any

EVIDENCE_STATUSES = {
    "detected",
    "inferred",
    "manual",
    "instrument",
    "unavailable",
    "unsupported",
    "error",
}
CONFIDENCE_LEVELS = {"high", "medium", "low"}
TEST_STATUSES = {
    "passed",
    "warning",
    "failed",
    "manual",
    "unsupported",
    "error",
    "skipped",
    "cancelled",
}
SEVERITIES = {"info", "warning", "error", "critical"}


def utc_now():
    return datetime.now(UTC).isoformat()


def evidence_ref(source, value):
    """Return a stable, non-reversible provenance reference for raw evidence."""
    payload = f"{source}\0{value if isinstance(value, str) else json.dumps(value, sort_keys=True, default=str)}"
    return "ev:" + hashlib.sha256(payload.encode("utf-8", errors="replace")).hexdigest()[:16]


@dataclass
class Evidence:
    """A single observed, inferred, manual, instrument or unavailable value."""

    name: str
    value: Any = None
    status: str = "unavailable"
    source: str = "unknown"
    timestamp: str = field(default_factory=utc_now)
    confidence: str = "medium"
    evidence_ref: str | None = None
    reason: str | None = None

    def __post_init__(self):
        if self.status not in EVIDENCE_STATUSES:
            raise ValueError(f"invalid evidence status: {self.status}")
        if self.confidence not in CONFIDENCE_LEVELS:
            raise ValueError(f"invalid confidence level: {self.confidence}")
        if self.evidence_ref is None and self.value is not None:
            self.evidence_ref = evidence_ref(self.source, self.value)

    def to_dict(self):
        return asdict(self)


def detected(name, value, source, confidence="high", raw=None):
    return Evidence(
        name=name,
        value=value,
        status="detected",
        source=source,
        confidence=confidence,
        evidence_ref=evidence_ref(source, raw if raw is not None else value),
    )


def inferred(name, value, source, reason, confidence="low", raw=None):
    return Evidence(
        name=name,
        value=value,
        status="inferred",
        source=source,
        confidence=confidence,
        reason=reason,
        evidence_ref=evidence_ref(source, raw if raw is not None else value),
    )


def manual(name, value, source="technician_input", confidence="high"):
    return Evidence(name=name, value=value, status="manual", source=source, confidence=confidence)


def instrument(name, value, instrument_id, confidence="high"):
    return Evidence(
        name=name,
        value=value,
        status="instrument",
        source=f"external_instrument:{instrument_id}",
        confidence=confidence,
        evidence_ref=evidence_ref(instrument_id, value),
    )


def unavailable(name, source, reason, status="unavailable"):
    if status not in {"unavailable", "unsupported", "error"}:
        raise ValueError("unavailable evidence status must be unavailable, unsupported or error")
    return Evidence(name=name, status=status, source=source, confidence="low", reason=reason)


@dataclass
class TestResult:
    """Outcome of one non-destructive diagnostic check."""

    key: str
    module: str
    title: str
    status: str = "unsupported"
    severity: str = "info"
    observed_evidence: list[Evidence] = field(default_factory=list)
    instructions: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    recommended_inspection_steps: list[str] = field(default_factory=list)
    required_tools: list[str] = field(default_factory=list)
    physical_inspection_required: str = "unknown"

    def __post_init__(self):
        if self.status not in TEST_STATUSES:
            raise ValueError(f"invalid test status: {self.status}")
        if self.severity not in SEVERITIES:
            raise ValueError(f"invalid severity: {self.severity}")

    def to_dict(self):
        data = asdict(self)
        data["observed_evidence"] = [item.to_dict() for item in self.observed_evidence]
        return data


@dataclass
class Finding:
    """Rule-based finding. Possible causes are never confirmed failures."""

    finding_id: str
    title: str
    category: str
    severity: str
    observed_evidence: list[dict[str, Any]] = field(default_factory=list)
    possible_causes: list[str] = field(default_factory=list)
    confidence_level: str = "low"
    confidence_rationale: str = ""
    recommended_inspection_steps: list[str] = field(default_factory=list)
    required_tools: list[str] = field(default_factory=list)
    physical_inspection_required: str = "unknown"
    limitations: list[str] = field(default_factory=list)

    def __post_init__(self):
        if self.severity not in SEVERITIES:
            raise ValueError(f"invalid severity: {self.severity}")
        if self.confidence_level not in CONFIDENCE_LEVELS:
            raise ValueError(f"invalid confidence level: {self.confidence_level}")
        if self.physical_inspection_required not in {"yes", "no", "unknown"}:
            raise ValueError("physical_inspection_required must be yes, no or unknown")

    def to_dict(self):
        return asdict(self)


@dataclass
class DeviceProfile:
    """Device identity collected with explicit per-field provenance."""

    serial: str = ""
    connection_mode: str = "unknown"
    fields: dict[str, Evidence] = field(default_factory=dict)
    capabilities: dict[str, bool] = field(default_factory=dict)

    def get(self, name, default=None):
        item = self.fields.get(name)
        return default if item is None else item.value

    def to_dict(self):
        return {
            "serial": self.serial,
            "connection_mode": self.connection_mode,
            "fields": {key: value.to_dict() for key, value in self.fields.items()},
            "capabilities": self.capabilities,
        }


@dataclass
class LogEvent:
    timestamp: str | None
    category: str
    severity: str
    summary: str
    correlation_key: str
    source: str = "logcat"
    evidence_ref: str | None = None

    def to_dict(self):
        return asdict(self)


@dataclass
class LogSummary:
    source: str
    line_count: int
    redacted_line_count: int
    categories: dict[str, int] = field(default_factory=dict)
    severities: dict[str, int] = field(default_factory=dict)
    repeated_events: list[dict[str, Any]] = field(default_factory=list)
    events: list[LogEvent] = field(default_factory=list)
    criteria: dict[str, str] = field(default_factory=dict)

    def to_dict(self):
        data = asdict(self)
        data["events"] = [event.to_dict() for event in self.events]
        return data


@dataclass
class DiagnosticSessionResult:
    created_at: str
    device: DeviceProfile
    modules: list[str] = field(default_factory=list)
    tests: list[TestResult] = field(default_factory=list)
    findings: list[Finding] = field(default_factory=list)
    log_summary: LogSummary | None = None
    instrument_states: list[dict[str, Any]] = field(default_factory=list)
    collection_notes: list[str] = field(default_factory=list)
    status: str = "completed"
    cancellation_reason: str | None = None

    def to_dict(self):
        return {
            "created_at": self.created_at,
            "device": self.device.to_dict(),
            "modules": self.modules,
            "tests": [test.to_dict() for test in self.tests],
            "findings": [finding.to_dict() for finding in self.findings],
            "log_summary": self.log_summary.to_dict() if self.log_summary else None,
            "instrument_states": self.instrument_states,
            "collection_notes": self.collection_notes,
            "status": self.status,
            "cancellation_reason": self.cancellation_reason,
        }


__all__ = [
    "CONFIDENCE_LEVELS",
    "EVIDENCE_STATUSES",
    "SEVERITIES",
    "TEST_STATUSES",
    "DeviceProfile",
    "DiagnosticSessionResult",
    "Evidence",
    "Finding",
    "LogEvent",
    "LogSummary",
    "TestResult",
    "detected",
    "evidence_ref",
    "inferred",
    "instrument",
    "manual",
    "unavailable",
    "utc_now",
]
