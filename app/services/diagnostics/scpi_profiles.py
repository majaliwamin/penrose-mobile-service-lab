"""Strict, read-only SCPI profile support for explicitly validated bench instruments.

No generic commands are sent to unknown devices. Profiles must be supplied by
maintainers only after checking the instrument's official programming manual.
"""
from dataclasses import dataclass
import math
import re


@dataclass(frozen=True)
class SCPIReading:
    instrument_identity: str
    metric: str
    value: float | None
    unit: str
    status: str
    command: str | None = None
    reason: str | None = None


@dataclass(frozen=True)
class SCPIReadProfile:
    """A manufacturer/model-specific set of read-only queries."""

    profile_id: str
    identity_contains: str
    queries: dict[str, tuple[str, str]]

    def __post_init__(self):
        if not self.profile_id.strip() or not self.identity_contains.strip():
            raise ValueError("profile_id and identity_contains are required")
        if not self.queries:
            raise ValueError("at least one approved read query is required")
        for metric, item in self.queries.items():
            if not isinstance(metric, str) or not re.fullmatch(r"[a-z][a-z0-9_]{0,63}", metric):
                raise ValueError("invalid SCPI metric key")
            if not isinstance(item, tuple) or len(item) != 2:
                raise ValueError("each query must contain a command and unit")
            command, unit = item
            if (not isinstance(command, str) or len(command) > 96
                    or not command.endswith("?")
                    or any(char in command for char in ";\\r\\n")
                    or not re.fullmatch(r"[A-Za-z0-9_:*?. ]+", command)):
                raise ValueError("SCPI profiles may contain only single, read-only query commands")
            if not isinstance(unit, str) or not unit or len(unit) > 16:
                raise ValueError("a valid unit is required for each query")


class SCPIReadSession:
    """Execute only profile-approved queries after exact model-family matching."""

    def __init__(self, resource, profile: SCPIReadProfile):
        self.resource = resource
        self.profile = profile
        self.identity = None

    def identify(self):
        # *IDN? is the only generic SCPI command used, solely for identification.
        identity = self.resource.query("*IDN?")
        if not isinstance(identity, str) or not identity.strip() or len(identity) > 512:
            raise ValueError("instrument returned an invalid identification response")
        if self.profile.identity_contains.casefold() not in identity.casefold():
            raise ValueError("instrument identity does not match the approved profile")
        self.identity = identity.strip()
        return self.identity

    def read(self, metric):
        if self.identity is None:
            return SCPIReading("", metric, None, "", "blocked",
                               reason="Identify and match the instrument before requesting readings.")
        item = self.profile.queries.get(metric)
        if item is None:
            return SCPIReading(self.identity, metric, None, "", "unsupported",
                               reason="Metric is not approved by this instrument profile.")
        command, unit = item
        try:
            raw = self.resource.query(command)
            value = float(str(raw).strip())
            if not math.isfinite(value):
                raise ValueError("non-finite measurement")
        except Exception as exc:  # noqa: BLE001 - preserve explicit instrument failure
            return SCPIReading(self.identity, metric, None, unit, "error", command,
                               f"{type(exc).__name__}: {exc}")
        return SCPIReading(self.identity, metric, value, unit, "instrument", command)


__all__ = ["SCPIReadProfile", "SCPIReading", "SCPIReadSession"]
