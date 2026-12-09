"""Audited, technician-initiated multi-transport connectivity service.

Discovery is read-only. All state-changing actions are explicit, permission
checked, rate limited, strictly validated and written to the Phase 11
append-only hash-chained audit trail. Pairing codes and credentials are never
persisted, logged, exported or included in audit details.
"""

from __future__ import annotations

import time
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select
from sqlalchemy.exc import SQLAlchemyError

from app.core.database import init_db, session_scope
from app.models.device_history import DeviceObservationEvent
from app.services.diagnostics.redaction import mask_identifier, redact_value
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.rbac_service import RBACService

from .apple import assess_apple_devices
from .bluetooth import assess_bluetooth
from .config import ConnectivityConfig, validate_setting
from .models import DeviceEndpoint
from .technician_report import build_technician_report
from .toolchain import assess_toolchain as assess_toolchain_tools
from .usb import USBTransport
from .usb_diagnostics import assess_usb as assess_usb_devices
from .validation import (
    ConnectivityValidationError,
    mask_endpoint,
    validate_endpoint,
    validate_serial,
)
from .wifi import WiFiADBTransport

ACTION_PERMISSIONS = {
    "view": "diagnostics.view",
    "usb_diagnostics": "diagnostics.view",
    "discovery": "diagnostics.run",
    "mdns": "diagnostics.run",
    "connect": "diagnostics.run",
    "disconnect": "diagnostics.run",
    "tcpip": "diagnostics.run",
    "pair": "diagnostics.run",
    "settings": "settings.write",
    "audit": "audit.view",
}


class ConnectivityBlocked(RuntimeError):
    """Raised when repeated attempts exceed the configured rate limit."""


class ConnectivityWorkspaceService:
    """Cohesive API for USB, Wi-Fi ADB, mDNS and Bluetooth assessment."""

    def __init__(self, db_path=None, *, usb=None, wifi=None, audit=None, rbac=None,
                 config=None, environ=None):
        init_db(db_path)
        self.db_path = db_path
        self.usb = usb or USBTransport()
        self.wifi = wifi or WiFiADBTransport()
        self.audit = audit or AdminAuditService(db_path)
        self.rbac = rbac or RBACService(db_path)
        self.config = config or ConnectivityConfig.load(environ=environ)
        self.endpoints: dict[tuple[str, str], DeviceEndpoint] = {}
        self.errors: list[str] = []
        self._attempts: dict[tuple[str, str, str], list[float]] = {}
        self._tool_path_targets: list[object] = []
        # Process-local, redacted session history; no raw endpoints are retained.
        self._session_events: list[dict] = []
        self._session_last_states: dict[tuple[str, str], str] = {}
        self._session_id = str(uuid.uuid4())
        self._publish_tool_paths()

    # ------------------------------------------------------------------ helpers
    @staticmethod
    def _raw_runner(transport):
        """Return the underlying runner behind a transport's safe wrapper."""
        safe_runner = getattr(transport, "runner", None)
        return getattr(safe_runner, "runner", safe_runner)

    def _publish_tool_paths(self):
        """Apply explicit tool overrides to connectivity and registered runners."""
        paths = self.config.tool_paths()
        targets = [
            self._raw_runner(self.usb),
            self._raw_runner(self.wifi),
            *self._tool_path_targets,
        ]
        seen: list[object] = []
        for target in targets:
            if target is None or any(target is item for item in seen):
                continue
            setter = getattr(target, "set_executable_paths", None)
            if callable(setter):
                setter(paths)
            seen.append(target)

    def register_tool_path_target(self, target):
        """Register another CommandRunner so settings apply application-wide."""
        if target is not None and not any(target is item for item in self._tool_path_targets):
            self._tool_path_targets.append(target)
        self._publish_tool_paths()

    @staticmethod
    def _identity(identity=None):
        identity = identity or {}
        return {
            "actor": str(identity.get("actor") or "local-user"),
            "role": str(identity.get("role") or "administrator"),
        }

    def _record(self, action, identity, outcome, *, target_id="", **details):
        resolved = self._identity(identity)
        return self.audit.record(
            f"connectivity.{action}",
            actor=resolved["actor"],
            role=resolved["role"],
            target_type="device_endpoint",
            target_id=str(target_id or ""),
            outcome=outcome,
            **details,
        )

    def _require(self, identity, action):
        permission = ACTION_PERMISSIONS[action]
        try:
            self.rbac.require(self._identity(identity)["role"], permission)
        except PermissionError:
            self._record(
                action, identity, "blocked",
                reason="permission_denied", required_permission=permission,
            )
            raise

    def _throttled(self, identity, action, target):
        now = time.monotonic()
        key = (self._identity(identity)["actor"], action, str(target))
        recent = [stamp for stamp in self._attempts.get(key, []) if now - stamp < 60]
        if len(recent) >= self.config.max_attempts_per_minute:
            self._record(
                action, identity, "blocked", target_id=target,
                reason="rate_limit_exceeded",
                limit=self.config.max_attempts_per_minute,
            )
            raise ConnectivityBlocked(
                f"{action} attempts are rate limited; try again shortly"
            )
        recent.append(now)
        self._attempts[key] = recent
        return True

    @staticmethod
    def _detail(text, *secrets):
        result = redact_value(str(text or ""))[:240]
        for secret in secrets:
            if secret:
                result = result.replace(str(secret), "[REDACTED]")
        return result

    def _merge(self, endpoints):
        for endpoint in endpoints:
            key = (endpoint.transport, endpoint.serial)
            existing = self.endpoints.get(key)
            if existing:
                existing.properties.update(endpoint.properties)
                existing.capabilities.update(endpoint.capabilities)
                for note in endpoint.notes:
                    if note not in existing.notes:
                        existing.notes.append(note)
                existing.last_seen = endpoint.last_seen
                existing.connection_state = endpoint.connection_state
                existing.confidence = endpoint.confidence
            else:
                self.endpoints[key] = endpoint

    def _remove(self, *, endpoint=None, transport=None):
        for key, item in list(self.endpoints.items()):
            if transport and item.transport not in transport:
                continue
            if endpoint and item.serial != endpoint and item.endpoint != endpoint:
                continue
            del self.endpoints[key]

    def _replace_snapshot(self, transports, endpoints):
        """Replace successful transport snapshots without losing device history.

        Failed scans are handled separately by _mark_snapshot_stale. A
        successful scan is authoritative for the selected transports, but
        matching devices retain their original first_seen timestamp. When a
        device reappears, its last_seen and confidence are refreshed and stale
        warning notes are cleared.
        """
        transports = set(transports)
        previous = {
            key: item for key, item in self.endpoints.items()
            if item.transport in transports
        }
        for key in list(previous):
            self.endpoints.pop(key, None)

        stale_note = "Latest discovery failed; this connection state may be stale."
        for endpoint in endpoints:
            key = (endpoint.transport, endpoint.serial)
            prior = previous.get(key)
            if prior is not None:
                endpoint.first_seen = prior.first_seen
                endpoint.notes = [
                    note for note in endpoint.notes
                    if note != stale_note
                ]
                endpoint.confidence = "high" if endpoint.transport.startswith("usb_") else endpoint.confidence
            self._merge([endpoint])

    def _mark_snapshot_stale(self, transports):
        """Retain last-known rows after a failed scan, but lower their confidence."""
        for item in self.endpoints.values():
            if item.transport in transports:
                note = "Latest discovery failed; this connection state may be stale."
                if note not in item.notes:
                    item.notes.append(note)
                item.confidence = "low"

    @staticmethod
    def _freshness(item, *, now=None):
        """Classify observation age without treating age as proof of disconnection."""
        now = now or datetime.now(UTC)
        try:
            seen = datetime.fromisoformat(item.last_seen)
            if seen.tzinfo is None:
                seen = seen.replace(tzinfo=UTC)
            age = max(0, int((now - seen).total_seconds()))
        except (TypeError, ValueError):
            age = None
        if (
            any("Latest discovery failed" in note for note in item.notes)
            or age is None
            or age > 300
        ):
            status = "stale"
        elif age > 90:
            status = "aging"
        else:
            status = "fresh"
        return {
            "status": status,
            "age_seconds": age,
            "thresholds_seconds": {"fresh_max": 90, "aging_max": 300},
            "meaning": "Observation age only; stale does not prove the device disconnected.",
        }

    def _persist_session_event(self, event):
        """Persist only redacted identifiers and bounded diagnostic metadata."""
        if not getattr(self, "db_path", None):
            return
        try:
            observed_at = datetime.fromisoformat(event["observed_at"])
            with session_scope(self.db_path) as session:
                session.add(DeviceObservationEvent(
                    session_id=self._session_id,
                    observed_at=observed_at,
                    event=event["event"],
                    device_id=event.get("device_id", ""),
                    transport=event.get("transport", ""),
                    endpoint_masked=event.get("endpoint_masked", ""),
                    connection_state=event.get("connection_state", ""),
                    freshness=event.get("freshness", ""),
                    detail_redacted=event.get("detail", ""),
                ))
                cutoff = datetime.now(UTC) - timedelta(days=30)
                session.execute(delete(DeviceObservationEvent).where(
                    DeviceObservationEvent.observed_at < cutoff
                ))
                excess = session.scalars(
                    select(DeviceObservationEvent.id)
                    .order_by(DeviceObservationEvent.observed_at.desc())
                    .offset(5000)
                ).all()
                if excess:
                    session.execute(delete(DeviceObservationEvent).where(
                        DeviceObservationEvent.id.in_(excess)
                    ))
        except SQLAlchemyError as exc:
            self.errors.append(f"Device history persistence unavailable: {type(exc).__name__}")

    def _capture_session_observations(self, *, scan_failed=False):
        """Append bounded, redacted events and persist them for 30 days."""
        observed_at = datetime.now(UTC).isoformat()
        if scan_failed and not self.endpoints:
            event = {
                "observed_at": observed_at,
                "event": "scan_failed",
                "detail": "Discovery failed; no device state was changed.",
            }
            self._session_events.append(event)
            self._persist_session_event(event)
        for item in self.endpoints.values():
            key = (item.transport, item.device_id)
            previous = self._session_last_states.get(key)
            event = {
                "observed_at": observed_at,
                "event": "state_changed" if previous and previous != item.connection_state else "observed",
                "device_id": item.device_id,
                "transport": item.transport,
                "endpoint_masked": item.endpoint_masked,
                "connection_state": item.connection_state,
                "freshness": self._freshness(item)["status"],
            }
            self._session_events.append(event)
            self._persist_session_event(event)
            self._session_last_states[key] = item.connection_state
        self._session_events = self._session_events[-500:]

    def session_timeline(self, identity=None, *, limit=100):
        """Return bounded persistent, redacted history under diagnostics.view."""
        self._require(identity, "view")
        limit = max(1, min(int(limit), 200))
        if getattr(self, "db_path", None):
            try:
                with session_scope(self.db_path) as session:
                    rows = session.scalars(
                        select(DeviceObservationEvent)
                        .order_by(DeviceObservationEvent.observed_at.desc(), DeviceObservationEvent.id.desc())
                        .limit(limit)
                    ).all()
                    events = [{
                        "observed_at": row.observed_at.isoformat(),
                        "event": row.event,
                        "device_id": row.device_id or None,
                        "transport": row.transport or None,
                        "endpoint_masked": row.endpoint_masked or None,
                        "connection_state": row.connection_state or None,
                        "freshness": row.freshness or None,
                        "detail": row.detail_redacted or None,
                    } for row in rows]
                    count = session.scalar(select(func.count()).select_from(DeviceObservationEvent)) or 0
                return {
                    "scope": "persistent_device_history",
                    "persistent": True,
                    "retention_days": 30,
                    "maximum_events": 5000,
                    "event_count": count,
                    "events": events,
                    "freshness_policy": {
                        "fresh_seconds": "0-90",
                        "aging_seconds": "91-300",
                        "stale_seconds": "over 300 or latest discovery failed",
                        "note": "Age is not proof of disconnection.",
                    },
                }
            except SQLAlchemyError as exc:
                self.errors.append(f"Device history read unavailable: {type(exc).__name__}")
        return {
            "scope": "current_application_session",
            "persistent": False,
            "event_count": len(self._session_events),
            "events": list(reversed(self._session_events[-limit:])),
            "freshness_policy": {
                "fresh_seconds": "0-90",
                "aging_seconds": "91-300",
                "stale_seconds": "over 300 or latest discovery failed",
                "note": "Persistent history is unavailable; this fallback clears on restart.",
            },
        }

    # ------------------------------------------------------------------- reads
    def require_view(self, identity=None):
        """Enforce read access and audit a denial."""
        self._require(identity, "view")

    def assessments(self, identity=None):
        usb_adb = bool(self.usb.runner.runner.locate("adb"))
        usb_fastboot = bool(self.usb.runner.runner.locate("fastboot"))
        usb_status = (
            "available" if usb_adb and usb_fastboot
            else "partial" if usb_adb or usb_fastboot
            else "unavailable"
        )
        return [
            {
                "transport": "usb",
                "supported": usb_adb or usb_fastboot,
                "status": usb_status,
                "detail": (
                    "USB ADB and Fastboot enumeration is available."
                    if usb_status == "available" else
                    "Only one USB tool was found; the other transport is unavailable."
                    if usb_status == "partial" else
                    "ADB and Fastboot were not found on PATH or via ADB_PATH/FASTBOOT_PATH."
                ),
                "capabilities": {"adb": usb_adb, "fastboot": usb_fastboot},
                "limitations": [
                    ("No cable brand or model identity is inferred; any data-capable cable "
                     "that makes the device appear and authorises ADB is accepted."),
                    "Multiple devices across ports and hubs are enumerated independently.",
                ],
            },
            self.wifi.capability(timeout=self.config.connect_timeout_seconds),
            assess_bluetooth(),
        ]

    def assess_toolchain(self):
        """Read-only ADB/Fastboot path and version diagnostics."""
        return assess_toolchain_tools(
            self._raw_runner(self.usb),
            timeout=max(1, min(5, self.config.connect_timeout_seconds)),
        )

    def toolchain(self, identity=None):
        self._require(identity, "view")
        return self.assess_toolchain()

    def apple_diagnostics(self, identity=None):
        """Read-only Apple product metadata from devices already trusted by this host."""
        self._require(identity, "view")
        return assess_apple_devices(
            self._raw_runner(self.usb),
            timeout=max(1, min(10, self.config.discovery_timeout_seconds)),
        )

    def usb_diagnostics(self, identity=None):
        """Read-only ADB/Fastboot enumeration probe with masked evidence."""
        self._require(identity, "usb_diagnostics")
        return assess_usb_devices(
            self._raw_runner(self.usb),
            timeout=max(1, min(30, self.config.discovery_timeout_seconds)),
        )

    def devices(self, identity=None, *, include_target=False):
        resolved = self._identity(identity)
        if include_target:
            include_target = self.rbac.has_permission(
                resolved["role"], ACTION_PERMISSIONS["connect"]
            )
        ordered = sorted(
            self.endpoints.values(),
            key=lambda item: (item.transport, item.device_id, item.endpoint_masked),
        )
        rows = [item.to_dict(include_target=include_target) for item in ordered]
        now = datetime.now(UTC)
        for row, item in zip(rows, ordered):
            row["freshness"] = self._freshness(item, now=now)
        return rows

    def transport_reconciliation(self):
        """Group observations only when the exact stable device identifier matches.

        Different USB serials and Wi-Fi host:port values are never joined using
        model metadata. Those weaker matches remain advisory handover candidates.
        """
        groups = {}
        for item in self.endpoints.values():
            group = groups.setdefault(item.device_id, {
                "device_id": item.device_id,
                "identity_basis": "same_observed_identifier",
                "observations": [],
                "transports": [],
                "connection_states": {},
                "first_seen": item.first_seen,
                "last_seen": item.last_seen,
            })
            group["observations"].append({
                "transport": item.transport,
                "connection_state": item.connection_state,
                "endpoint_masked": item.endpoint_masked,
                "discovery_source": item.discovery_source,
                "provenance": item.provenance,
                "confidence": item.confidence,
                "capabilities": dict(item.capabilities),
                "last_seen": item.last_seen,
            })
            if item.transport not in group["transports"]:
                group["transports"].append(item.transport)
            group["connection_states"][item.transport] = item.connection_state
            group["first_seen"] = min(group["first_seen"], item.first_seen)
            group["last_seen"] = max(group["last_seen"], item.last_seen)

        results = sorted(groups.values(), key=lambda group: group["device_id"])
        for group in results:
            group["transports"].sort()
            group["observations"].sort(
                key=lambda observation: (
                    observation["transport"], observation["endpoint_masked"]
                )
            )
            group["observation_count"] = len(group["observations"])
            group["cross_transport_match"] = len(group["transports"]) > 1
        return {
            "group_count": len(results),
            "groups": results,
            "policy": (
                "exact_identifier_only; model_metadata_candidates_are_not_merged"
            ),
        }

    def _handover_diagnostics(self):
        """Report cautious cross-transport identity candidates without merging.

        ADB serials and Wi-Fi host:port values are different identifier
        namespaces. Shared model/product/device metadata is only a candidate
        signal, never proof that two observations are the same handset.
        """
        usb_rows = [
            item for item in self.endpoints.values()
            if item.transport == "usb_adb"
        ]
        wifi_rows = [
            item for item in self.endpoints.values()
            if item.transport == "wifi_adb"
        ]
        candidates = []
        for usb in usb_rows:
            for wifi in wifi_rows:
                shared = []
                for key in ("manufacturer", "model", "device", "product"):
                    left = str(usb.properties.get(key, "")).strip().casefold()
                    right = str(wifi.properties.get(key, "")).strip().casefold()
                    if left and right and left == right:
                        shared.append(key)
                if not shared:
                    continue
                candidates.append({
                    "usb_device_id": usb.device_id,
                    "wifi_device_id": wifi.device_id,
                    "usb_endpoint_masked": usb.endpoint_masked,
                    "wifi_endpoint_masked": wifi.endpoint_masked,
                    "shared_metadata": shared,
                    "assessment": "possible_same_device",
                    "confidence": "low",
                    "automatic_merge": False,
                    "detail": (
                        "Metadata matches across transports, but this is not "
                        "sufficient to prove device identity. Verify on the handset."
                    ),
                })
        return {
            "candidate_count": len(candidates),
            "candidates": candidates,
            "policy": "metadata_candidates_only_no_cross_transport_auto_merge",
        }

    def snapshot(self, identity=None, *, include_target=False):
        self._require(identity, "view")
        return {
            "service": "connectivity",
            "generated_at": datetime.now(UTC).isoformat(),
            "devices": self.devices(identity, include_target=include_target),
            "handover_diagnostics": self._handover_diagnostics(),
            "transport_reconciliation": self.transport_reconciliation(),
            "session_timeline": self.session_timeline(identity),
            "transports": self.assessments(identity),
            "toolchain": self.assess_toolchain(),
            "settings": self.config.to_dict(),
            "errors": [redact_value(error) for error in self.errors],
            "safety": {
                "device_modification": "disabled",
                "auto_connect": "disabled",
                "pairing_code_storage": "never",
                "cable_identity": "not_inferred",
                "bluetooth_transport": "unsupported",
            },
        }

    def technician_report(self, identity=None, *, usb_diagnosis=None):
        """Build a consolidated, redacted report from already-collected evidence.

        This method does not run discovery or device commands. USB diagnosis is
        included only when the caller explicitly supplies a prior read-only
        usb_diagnostics result.
        """
        self._require(identity, "view")
        report = build_technician_report(
            generated_at=datetime.now(UTC).isoformat(),
            devices=self.devices(identity),
            usb_diagnosis=usb_diagnosis,
            transport_reconciliation=self.transport_reconciliation(),
            session_timeline=self.session_timeline(identity),
            errors=[redact_value(error) for error in self.errors],
        )
        self._record(
            "view", identity, "completed",
            report_type="technician_diagnostic_report",
            device_count=report["summary"]["device_count"],
            finding_count=report["summary"]["finding_count"],
        )
        return report

    # ----------------------------------------------------------------- actions
    def refresh(self, identity=None):
        self._require(identity, "discovery")
        self._throttled(identity, "discovery", "all")
        endpoints, errors = self.usb.discover(
            timeout=self.config.discovery_timeout_seconds
        )
        # ADB and Fastboot are scanned together. Replace their prior snapshot
        # only when both commands completed; otherwise retain last-known rows
        # and label them stale instead of silently reporting disconnection.
        usb_transports = {"usb_adb", "usb_fastboot", "wifi_adb"}
        if errors:
            self._mark_snapshot_stale(usb_transports)
        else:
            self._replace_snapshot(usb_transports, endpoints)
        self.errors = [redact_value(error) for error in errors]
        self._capture_session_observations(scan_failed=bool(errors))
        outcome = "completed" if not errors else "completed_with_errors"
        self._record(
            "discovery", identity, outcome,
            device_count=len(endpoints), error_count=len(errors),
        )
        return self.snapshot(identity, include_target=True)

    def mdns(self, identity=None):
        self._require(identity, "mdns")
        self._throttled(identity, "mdns", "all")
        result = self.wifi.mdns(timeout=self.config.discovery_timeout_seconds)
        endpoints = result.get("endpoints", [])
        correlated = []
        if result["status"] == "ok":
            # mDNS is discovery evidence, not proof of a live ADB connection.
            adb_devices = [
                item for item in self.endpoints.values()
                if item.transport == "wifi_adb"
            ]
            paired_devices = [
                item for item in self.endpoints.values()
                if item.transport == "wifi_adb_paired"
            ]

            def endpoint_host(value):
                text = str(value or "")
                if text.startswith("[") and "]:" in text:
                    return text[1:text.index("]")].lower()
                return text.rsplit(":", 1)[0].lower()

            for item in endpoints:
                service_name = str(item.properties.get("service", ""))
                is_pairing = "pairing" in service_name
                host = endpoint_host(item.endpoint)
                adb_match = next(
                    (device for device in adb_devices if device.endpoint == item.endpoint),
                    None,
                )
                paired_match = next(
                    (device for device in paired_devices
                     if device.endpoint == item.endpoint
                     or endpoint_host(device.endpoint) == host),
                    None,
                )

                if adb_match:
                    item.connection_state = adb_match.connection_state
                    item.capabilities.update(adb_match.capabilities)
                    item.notes.append(
                        f"Matched to ADB device-list state: {adb_match.connection_state}."
                    )
                    correlation = (
                        "adb_connected"
                        if adb_match.connection_state == "authorized"
                        else "adb_visible"
                    )
                elif paired_match:
                    item.connection_state = "paired"
                    item.notes.append(
                        "Matched to a successful explicit ADB pairing record; connection is not implied."
                    )
                    correlation = "paired_not_connected"
                elif is_pairing:
                    item.connection_state = "pairing_required"
                    item.notes.append("Pairing service discovered; no successful pairing is recorded.")
                    correlation = "pairing_available"
                else:
                    item.connection_state = "discovered"
                    item.notes.append(
                        "Connect service discovered but absent from the current ADB device list."
                    )
                    correlation = "discovered_not_connected"

                correlated.append({
                    "endpoint_masked": item.endpoint_masked,
                    "service": service_name,
                    "state": item.connection_state,
                    "correlation": correlation,
                })
            self._replace_snapshot({"mdns_adb"}, endpoints)
        else:
            self._mark_snapshot_stale({"mdns_adb"})
        payload = {
            "status": result["status"],
            "detail": result["detail"],
            "count": len(endpoints),
            "endpoints": [
                item.to_dict(include_target=True) for item in endpoints
            ],
            "correlation": correlated,
            "errors": [redact_value(error) for error in result.get("errors", [])],
        }
        self._record(
            "mdns", identity,
            "completed" if result["status"] == "ok" else result["status"],
            service_count=len(endpoints), status=result["status"],
        )
        return payload

    def connect(self, identity=None, endpoint=None):
        self._require(identity, "connect")
        target = validate_endpoint(endpoint)
        masked = mask_endpoint(target)
        self._throttled(identity, "connect", masked)
        result = self.wifi.connect(target, timeout=self.config.connect_timeout_seconds)
        if result["success"]:
            self._merge([DeviceEndpoint(
                serial=target,
                transport="wifi_adb",
                connection_state="authorized",
                endpoint=target,
                display_name=masked,
                discovery_source="adb connect",
                properties={},
                capabilities={"adb_shell": True, "fastboot": False, "diagnostics": True},
                notes=["Connection reported by adb connect; refresh to confirm state."],
                limitations=["Wi-Fi reachability was reported by ADB, not independently probed."],
                confidence="medium",
            )])
        payload = {
            **result,
            "detail": self._detail(result["detail"], target),
        }
        self._record(
            "connect", identity,
            "success" if result["success"] else "failed",
            target_id=masked, endpoint_masked=masked,
            returncode=result["returncode"],
        )
        return payload

    def disconnect(self, identity=None, endpoint=None):
        self._require(identity, "disconnect")
        target = validate_endpoint(endpoint) if endpoint else None
        masked = mask_endpoint(target) if target else "all endpoints"
        self._throttled(identity, "disconnect", masked)
        result = self.wifi.disconnect(target, timeout=self.config.connect_timeout_seconds)
        if result["success"]:
            self._remove(endpoint=target, transport={"wifi_adb", "wifi_adb_paired"})
        payload = {
            **result,
            "detail": self._detail(result["detail"], target),
        }
        self._record(
            "disconnect", identity,
            "success" if result["success"] else "failed",
            target_id=masked, endpoint_masked=masked,
            returncode=result["returncode"],
        )
        return payload

    def tcpip(self, identity=None, port=None, serial=None):
        self._require(identity, "tcpip")
        selected_port = self.config.validated_tcpip_port(port)
        selected_serial = validate_serial(serial) if serial else None
        target = selected_serial or f"tcpip:{selected_port}"
        self._throttled(identity, "tcpip", target)
        result = self.wifi.enable_tcpip(
            selected_port, serial=selected_serial,
            timeout=self.config.connect_timeout_seconds,
        )
        if result["success"] and selected_serial:
            for item in self.endpoints.values():
                if item.serial == selected_serial:
                    note = f"TCP/IP mode reported on port {selected_port}."
                    if note not in item.notes:
                        item.notes.append(note)
        payload = {
            **result,
            "detail": self._detail(result["detail"], selected_serial),
            "serial_masked": mask_identifier(selected_serial) if selected_serial else None,
        }
        self._record(
            "tcpip", identity,
            "success" if result["success"] else "failed",
            target_id=target if selected_serial else f"port:{selected_port}",
            port=selected_port,
            serial_masked=payload["serial_masked"],
            returncode=result["returncode"],
        )
        return payload

    def pair(self, identity=None, endpoint=None, pairing_code=None):
        self._require(identity, "pair")
        target = validate_endpoint(endpoint)
        masked = mask_endpoint(target)
        self._throttled(identity, "pair", masked)
        result = self.wifi.pair(
            target, pairing_code, timeout=self.config.pair_timeout_seconds
        )
        if result["success"]:
            self._merge([DeviceEndpoint(
                serial=target,
                transport="wifi_adb_paired",
                connection_state="paired",
                endpoint=target,
                display_name=masked,
                discovery_source="adb pair",
                properties={},
                capabilities={"adb_shell": False, "fastboot": False, "diagnostics": False},
                notes=["Pairing succeeded; it does not establish an ADB connection."],
                limitations=["Connect explicitly with the wireless debugging connection endpoint."],
                confidence="medium",
            )])
        payload = {
            **result,
            "detail": self._detail(result["detail"], target),
            "pairing_code": "[REDACTED]",
        }
        self._record(
            "pair", identity,
            "success" if result["success"] else "failed",
            target_id=masked, endpoint_masked=masked,
            pairing_code="[REDACTED]",
            returncode=result["returncode"],
        )
        return payload

    def settings(self, identity=None, values=None):
        self._require(identity, "settings")
        values = values or {}
        if not isinstance(values, dict):
            raise ConnectivityValidationError("settings must be a JSON object")
        validated = {}
        for key, value in values.items():
            validated[key] = validate_setting(key, value)
        self._throttled(identity, "settings", "config")
        merged = self.config.to_dict()
        merged.update(validated)
        self.config = ConnectivityConfig.from_mapping(merged)
        self._publish_tool_paths()
        self._record(
            "settings", identity, "updated",
            target_id="connectivity_config", changed_keys=sorted(validated),
            values=validated,
        )
        return self.config.to_dict()

    def audit_events(self, identity=None, *, limit=200):
        self._require(identity, "audit")
        limit = max(1, min(int(limit), 500))
        return [
            event for event in self.audit.list_events(limit=limit * 4)
            if str(event.get("action", "")).startswith("connectivity.")
        ][:limit]

    def audit_blocked(self, identity=None, action="view", reason="authentication_denied"):
        if action not in ACTION_PERMISSIONS:
            action = "view"
        self._record(action, identity, "blocked", reason=reason)
        return {"status": "blocked", "reason": reason}


__all__ = [
    "ACTION_PERMISSIONS",
    "ConnectivityBlocked",
    "ConnectivityValidationError",
    "ConnectivityWorkspaceService",
]
