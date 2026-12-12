"""Diagnostic sessions, reports, dead-phone assessment and mirror routes."""

from app.api.errors import APIError


class DiagnosticsRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_diagnostics(self, path, query):
        if path == "/api/diagnostics/dead-phone-raw-usb-scan":
            identity = self._connectivity_identity(query=query, action="usb_diagnostics")
            from app.services.connectivity.raw_usb import scan_raw_usb
            result = scan_raw_usb()
            result.update({
                "assessment_type": "dead_phone_raw_usb_scan",
                "device_power_or_state_changed": False,
                "interpretation": (
                    "A supported USB boot or recovery interface was enumerated. This confirms only "
                    "the reported USB mode, not that the phone is otherwise healthy."
                    if result.get("devices") else
                    "No allowlisted raw USB mode was enumerated. This does not prove the phone or motherboard is dead."
                ),
                "limitations": [
                    "VID/PID matches identify a USB interface mode, not the exact phone model or PCB revision.",
                    "Some preloader interfaces are brief and may be missed by a one-time scan.",
                    "Unknown or vendor-specific IDs are intentionally not classified.",
                    "No USB interface is claimed and no control, bulk or firmware operation is performed.",
                ],
            })
            return 200, result

        if path == "/api/diagnostics/dead-phone-usb-scan":
            identity = self._connectivity_identity(query=query, action="usb_diagnostics")
            evidence = self.connectivity.usb_diagnostics(identity)
            return 200, {
                "assessment_type": "dead_phone_read_only_usb_scan",
                "scope": "host-side ADB and Fastboot enumeration only",
                "raw_usb_boot_modes_scanned": False,
                "device_power_or_state_changed": False,
                "interpretation": (
                    "No enumeration is not proof of a dead motherboard. "
                    "A damaged port, cable, driver, host permission, battery or device boot state may prevent detection."
                ),
                "evidence": evidence,
            }
        if path == "/api/mirror":
            identity = self._connectivity_identity(query=query, action="view")
            return 200, self.mirror.status(identity)


        diagnostics = self.diagnostics
        if path == "/api/diagnostics/devices":
            return 200, diagnostics.list_devices()
        if path == "/api/diagnostics/modules":
            return 200, diagnostics.list_modules()
        if path == "/api/diagnostics/settings":
            return 200, diagnostics.settings()
        if path == "/api/diagnostics/sessions":
            filters = {}
            device = self._query_value(query, "device")
            repair = self._query_value(query, "repair_record_id")
            limit = self._query_value(query, "limit")
            if device:
                filters["device_serial_masked"] = device
            if repair:
                filters["repair_record_id"] = self._as_int(repair, "repair_record_id")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, diagnostics.list_sessions(**filters)
        if path.startswith("/api/diagnostics/session/"):
            session_id = self._as_int(path.rsplit("/", 1)[-1], "session_id")
            data = diagnostics.get_session(session_id)
            if data is None:
                raise APIError(404, f"diagnostic session {session_id} was not found")
            return 200, data
        if path == "/api/diagnostics/repair-records":
            limit = self._query_value(query, "limit")
            return 200, diagnostics.list_repair_records(self._as_int(limit, "limit") if limit else 50)
        if path == "/api/diagnostics/instruments":
            return 200, diagnostics.instruments()
        if path == "/api/diagnostics/instrument-capabilities":
            return 200, {
                "adapters": diagnostics.instrument_capabilities(),
                "physical_validation": "not_run",
                "note": "Driver availability is detected; no reading is simulated.",
            }
        if path == "/api/diagnostics/reports":
            filters = {}
            session = self._query_value(query, "session_id")
            limit = self._query_value(query, "limit")
            if session:
                filters["session_id"] = self._as_int(session, "session_id")
            if limit:
                filters["limit"] = self._as_int(limit, "limit")
            return 200, diagnostics.list_reports(**filters)
        if path.startswith("/api/diagnostics/report/"):
            artifact_id = self._as_int(path.rsplit("/", 1)[-1], "artifact_id")
            artifact = diagnostics.get_report(artifact_id)
            if artifact is None:
                raise APIError(404, f"report artifact {artifact_id} was not found")
            return 200, artifact
        return None

    def _post_dead_phone(self, path, body):
        if path == "/api/diagnostics/dead-phone-detection":
            identity = self._connectivity_identity(body=body, action="discovery")
            snapshot = self.connectivity.refresh(identity)
            adb_fastboot_devices = [
                device for device in snapshot.get("devices", [])
                if device.get("transport") in {"usb_adb", "usb_fastboot"}
            ]
            self._connectivity_identity(body=body, action="usb_diagnostics")
            from app.services.connectivity.raw_usb import scan_raw_usb
            raw_usb = scan_raw_usb()
            detected = adb_fastboot_devices + raw_usb.get("devices", [])
            return 200, {
                "assessment_type": "dead_phone_usb_discovery",
                "generated_at": snapshot.get("generated_at"),
                "scan_status": (
                    "completed_with_errors"
                    if snapshot.get("errors") or raw_usb.get("status") != "completed"
                    else "completed"
                ),
                "detected_devices": detected,
                "detected_device_count": len(detected),
                "adb_fastboot_count": len(adb_fastboot_devices),
                "raw_usb": raw_usb,
                "transport_capabilities": snapshot.get("transports", []),
                "errors": snapshot.get("errors", []) + raw_usb.get("errors", []),
                "interpretation": (
                    "One or more USB communication or boot-mode interfaces were detected. "
                    "This confirms only the observed interface state, not overall device health."
                    if detected else
                    "No supported ADB, Fastboot or allowlisted raw USB interface was detected. "
                    "This does not prove that the phone or motherboard is electrically dead."
                ),
                "limitations": [
                    "Raw USB identity is VID/PID mode-only and does not establish exact phone model or PCB revision.",
                    "Some preloader interfaces are brief and may be missed by a one-time scan.",
                    "Unknown vendor/product IDs are intentionally not classified.",
                    "No power is applied, no USB interface is claimed and no device state is changed.",
                    "A phone with a damaged or disconnected USB port must proceed to qualified model-specific board-side assessment.",
                ],
            }

        if path == "/api/diagnostics/dead-phone-assessment":
            self._identity(body=body, permission="diagnostics.view")
            from app.services.diagnostics.dead_phone_assessment import assess_dead_phone
            try:
                payload = body.get("assessment", body)
                return 200, assess_dead_phone(payload)
            except (TypeError, ValueError) as exc:
                raise APIError(400, str(exc)) from exc

    def _post_diagnostics(self, path, body):
        diagnostics = self.diagnostics
        if path == "/api/diagnostics/cancel":
            return 200, diagnostics.cancel(body.get("token"))
        if path == "/api/diagnostics/session":
            data = diagnostics.run_session(
                serial=body.get("serial"),
                modules=body.get("modules"),
                repair_record_id=body.get("repair_record_id"),
                observations=body.get("observations"),
                audio_consent=body.get("audio_consent", False),
                audio_consent_reference=body.get("audio_consent_reference"),
                include_logs=body.get("include_logs", True),
                cancel_token=body.get("cancel_token"),
            )
            return 201, data
        if path.startswith("/api/diagnostics/session/") and path.endswith("/link"):
            session_id = self._as_int(path.rsplit("/", 2)[-2], "session_id")
            repair_record_id = self._as_int(body.get("repair_record_id"), "repair_record_id")
            return 200, diagnostics.link_session(session_id, repair_record_id)
        if path.startswith("/api/diagnostics/session/") and path.endswith("/observation"):
            session_id = self._as_int(path.rsplit("/", 2)[-2], "session_id")
            text = body.get("text")
            if not isinstance(text, str) or not text.strip():
                raise APIError(400, "text is required")
            observation = diagnostics.add_observation(
                session_id, text, kind=body.get("kind", "observation"),
                author=body.get("author", "local-technician"),
            )
            return 201, observation
        if path == "/api/diagnostics/repair-record":
            record = diagnostics.create_repair_record(
                body.get("reference"), device_identifier=body.get("device_identifier"), notes=body.get("notes")
            )
            return 201, record
        if path == "/api/diagnostics/settings":
            return 200, diagnostics.update_settings(body.get("values", body))
        if path == "/api/diagnostics/report":
            session_id = self._as_int(body.get("session_id"), "session_id")
            artifact = diagnostics.export_report(
                session_id,
                report_format=body.get("format", "html"),
                repair_record_id=body.get("repair_record_id"),
            )
            return 201, artifact
        return None
