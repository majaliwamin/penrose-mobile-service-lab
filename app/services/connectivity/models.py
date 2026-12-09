"""Structured endpoint models for unified device connectivity."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime

from .validation import (
    mask_endpoint,
    normalize_state,
    normalize_transport,
    stable_device_id,
)


def _now():
    return datetime.now(UTC).isoformat()


@dataclass
class DeviceEndpoint:
    """One observed connection path to an Android device.

    ``serial`` and ``endpoint`` are local-only action targets for the
    authenticated technician UI. Only masked forms are persisted or exported.
    """

    serial: str
    transport: str
    connection_state: str
    endpoint: str
    discovery_source: str
    display_name: str = ""
    properties: dict = field(default_factory=dict)
    capabilities: dict = field(default_factory=dict)
    notes: list[str] = field(default_factory=list)
    limitations: list[str] = field(default_factory=list)
    provenance: str = "tool_observed"
    confidence: str = "high"
    first_seen: str = field(default_factory=_now)
    last_seen: str = field(default_factory=_now)

    def __post_init__(self):
        self.transport = normalize_transport(self.transport)
        self.connection_state = normalize_state(self.connection_state)
        self.serial = str(self.serial or "")
        self.endpoint = str(self.endpoint or self.serial)
        if not self.display_name:
            self.display_name = self.serial_masked

    @property
    def device_id(self):
        return stable_device_id(self.serial)

    @property
    def serial_masked(self):
        from app.services.diagnostics.redaction import mask_identifier

        return mask_identifier(self.serial) if self.serial else "[REDACTED]"

    @property
    def endpoint_masked(self):
        return mask_endpoint(self.endpoint)

    def storage_dict(self):
        """Compact, redacted record suitable for persistence."""
        return {
            "device_id": self.device_id,
            "transport": self.transport,
            "state": self.connection_state,
            "serial_masked": self.serial_masked,
            "endpoint_masked": self.endpoint_masked,
            "discovery_source": self.discovery_source,
            "properties": self.properties,
            "capabilities": self.capabilities,
            "last_seen": self.last_seen,
        }

    def to_dict(self, *, include_target=False):
        result = {
            "id": f"{self.transport}:{self.device_id}:{self.endpoint_masked}",
            "device_id": self.device_id,
            "serial_masked": self.serial_masked,
            "display_name": self.display_name,
            "transport": self.transport,
            "connection_state": self.connection_state,
            "endpoint_masked": self.endpoint_masked,
            "discovery_source": self.discovery_source,
            "properties": self.properties,
            "capabilities": self.capabilities,
            "notes": list(self.notes),
            "limitations": list(self.limitations),
            "provenance": self.provenance,
            "confidence": self.confidence,
            "first_seen": self.first_seen,
            "last_seen": self.last_seen,
        }
        from .device_identity import classify_android_properties

        result["identification"] = classify_android_properties(self.properties)
        if include_target:
            # Local-only action target; never persisted or included in reports.
            result["target"] = self.serial
        return result


@dataclass
class TransportAssessment:
    transport: str
    supported: bool
    status: str
    detail: str
    capabilities: dict = field(default_factory=dict)
    limitations: list[str] = field(default_factory=list)

    def to_dict(self):
        return {
            "transport": self.transport,
            "supported": self.supported,
            "status": self.status,
            "detail": self.detail,
            "capabilities": self.capabilities,
            "limitations": list(self.limitations),
        }


__all__ = ["DeviceEndpoint", "TransportAssessment"]
