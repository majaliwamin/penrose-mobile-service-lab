"""Main application window combining diagnostics, firmware and repair workflows."""

import json

from PySide6.QtCore import QThread, QTimer, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QMainWindow,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.engines.android_diagnostics.engine import AndroidDiagnosticEngine
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.repair import RepairWorkspaceService
from app.ui.firmware_workspace import FirmwareWorkspace


class DeviceDiagnosticsTab(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.engine = AndroidDiagnosticEngine()
        self.reports = []
        layout = QVBoxLayout(self)
        note = QLabel(
            "Read-only diagnostics. Use the report with the Firmware Workspace to assess compatibility. "
            "No device modification is performed."
        )
        note.setWordWrap(True)
        layout.addWidget(note)

        buttons = QHBoxLayout()
        read_button = QPushButton("Read connected devices")
        read_button.clicked.connect(self.read_devices)
        buttons.addWidget(read_button)
        buttons.addStretch()
        layout.addLayout(buttons)

        self.device_table = QTableWidget(0, 4)
        self.device_table.setHorizontalHeaderLabels(["Serial", "Mode", "Manufacturer", "Model"])
        self.device_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.device_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.device_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.device_table.itemSelectionChanged.connect(self._show_selected_report)
        layout.addWidget(self.device_table)

        self.report_view = QPlainTextEdit()
        self.report_view.setReadOnly(True)
        layout.addWidget(self.report_view)

    def read_devices(self):
        try:
            self.reports = self.engine.diagnose_all()
        except Exception as exc:  # noqa: BLE001 - diagnostic collection must not close the UI
            self.report_view.setPlainText(f"Diagnostic collection failed: {type(exc).__name__}: {exc}")
            return
        self.device_table.setRowCount(0)
        for index, report in enumerate(self.reports):
            self.device_table.insertRow(index)
            device = report.device
            values = [
                device.serial, device.connection_mode,
                device.manufacturer or "-", device.model or "-",
            ]
            for column, value in enumerate(values):
                self.device_table.setItem(index, column, QTableWidgetItem(str(value)))
        if self.reports:
            self.device_table.selectRow(0)
        else:
            self.report_view.setPlainText("No devices detected.")

    def _show_selected_report(self):
        selected = self.device_table.selectionModel().selectedRows()
        if not selected or not self.reports:
            return
        index = selected[0].row()
        if index < len(self.reports):
            self.report_view.setPlainText(
                json.dumps(self.reports[index].to_dict(), indent=2, ensure_ascii=False)
            )

    def selected_report(self):
        selected = self.device_table.selectionModel().selectedRows()
        if not selected or not self.reports:
            return None
        return self.reports[selected[0].row()]


class DiagnosticsWorker(QThread):
    """Runs the non-destructive suite off the UI thread."""

    progressed = Signal(str, int)
    completed = Signal(dict)
    failed = Signal(str)

    def __init__(self, service, options, token, parent=None):
        super().__init__(parent)
        self.service = service
        self.options = options
        self.token = token

    def run(self):
        try:
            result = self.service.run_session(
                progress=lambda stage, percent: self.progressed.emit(stage, percent),
                cancel_token=self.token,
                **self.options,
            )
            self.completed.emit(result)
        except Exception as exc:  # noqa: BLE001 - report errors to the UI thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class HardwareDiagnosticsTab(QWidget):
    """Phase 8 evidence-based Android hardware diagnostics workspace."""

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.service = DiagnosticsWorkspaceService(db_path)
        self.current_session = None
        self.worker = None
        self.cancel_token = None
        self.device_rows = []

        layout = QVBoxLayout(self)
        safety = QLabel(
            "Non-destructive diagnostics only. No flashing, unlocking, device writes, destructive storage tests, "
            "audio recording or personal image capture. Missing values are shown as unavailable/unsupported."
        )
        safety.setWordWrap(True)
        layout.addWidget(safety)

        controls = QHBoxLayout()
        self.device_combo = QComboBox()
        controls.addWidget(self.device_combo)
        refresh_devices = QPushButton("Refresh devices")
        refresh_devices.clicked.connect(self.refresh_devices)
        controls.addWidget(refresh_devices)
        self.run_button = QPushButton("Run non-destructive suite")
        self.run_button.clicked.connect(self.run_suite)
        controls.addWidget(self.run_button)
        self.cancel_button = QPushButton("Cancel after current step")
        self.cancel_button.setEnabled(False)
        self.cancel_button.clicked.connect(self.cancel_suite)
        controls.addWidget(self.cancel_button)
        layout.addLayout(controls)

        self.progress = QProgressBar()
        self.progress.setRange(0, 100)
        layout.addWidget(self.progress)
        self.status_view = QPlainTextEdit()
        self.status_view.setReadOnly(True)
        self.status_view.setMaximumHeight(90)
        layout.addWidget(self.status_view)

        self.module_group = QGroupBox("Diagnostic modules")
        module_layout = QHBoxLayout()
        self.module_checks = {}
        for key, label in self.service.list_modules().items():
            checkbox = QCheckBox(label)
            checkbox.setChecked(True)
            self.module_checks[key] = checkbox
            module_layout.addWidget(checkbox)
        self.module_group.setLayout(module_layout)
        layout.addWidget(self.module_group)

        options = QHBoxLayout()
        self.include_logs = QCheckBox("Include redacted log analysis")
        self.include_logs.setChecked(True)
        options.addWidget(self.include_logs)
        self.audio_consent = QCheckBox("Explicit recording-test permission")
        options.addWidget(self.audio_consent)
        layout.addLayout(options)

        self.results_table = QTableWidget(0, 4)
        self.results_table.setHorizontalHeaderLabels(["Module", "Test", "Status", "Evidence"])
        self.results_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.results_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        layout.addWidget(self.results_table)

        self.findings_view = QPlainTextEdit()
        self.findings_view.setReadOnly(True)
        self.findings_view.setPlaceholderText("Rule-based findings appear here with evidence, confidence and next steps.")
        layout.addWidget(self.findings_view)

        form = QFormLayout()
        self.observation_kind = QComboBox()
        self.observation_kind.addItems(["observation", "recommendation"])
        form.addRow("Kind", self.observation_kind)
        self.observation_text = QPlainTextEdit()
        self.observation_text.setMaximumHeight(80)
        form.addRow("Redacted note", self.observation_text)
        layout.addLayout(form)
        observation_buttons = QHBoxLayout()
        add_observation = QPushButton("Add observation")
        add_observation.clicked.connect(self.add_observation)
        observation_buttons.addWidget(add_observation)
        export_html = QPushButton("Export HTML")
        export_html.clicked.connect(lambda: self.export_report("html"))
        observation_buttons.addWidget(export_html)
        export_pdf = QPushButton("Export PDF")
        export_pdf.clicked.connect(lambda: self.export_report("pdf"))
        observation_buttons.addWidget(export_pdf)
        layout.addLayout(observation_buttons)

        repair_layout = QHBoxLayout()
        self.repair_reference = QComboBox()
        self.repair_reference.setEditable(True)
        self.repair_device = QLabel("")
        refresh_repair = QPushButton("Load repair records")
        refresh_repair.clicked.connect(self.refresh_repair_records)
        repair_layout.addWidget(self.repair_reference)
        repair_layout.addWidget(self.repair_device)
        repair_layout.addWidget(refresh_repair)
        link_repair = QPushButton("Link selected session")
        link_repair.clicked.connect(self.link_repair)
        repair_layout.addWidget(link_repair)
        layout.addLayout(repair_layout)
        self.refresh_devices()
        self.refresh_repair_records()

    def refresh_devices(self):
        try:
            data = self.service.list_devices()
        except Exception as exc:  # noqa: BLE001 - UI must remain usable
            self.status_view.setPlainText(f"Device discovery failed: {exc}")
            return
        self.device_rows = data["devices"]
        self.device_combo.clear()
        self.device_combo.addItem("No device connected", "")
        for device in self.device_rows:
            self.device_combo.addItem(
                f"{device['serial']} — {device['mode']} ({device['interface']})", device["serial"]
            )
        self.status_view.setPlainText(
            f"{len(self.device_rows)} device(s). ADB: {data['capabilities']['adb']}; "
            f"Fastboot: {data['capabilities']['fastboot']}. " + " ".join(data["errors"])
        )

    def refresh_repair_records(self):
        current = self.repair_reference.currentText()
        self.repair_reference.clear()
        for record in self.service.list_repair_records():
            self.repair_reference.addItem(record["reference"], record["id"])
        self.repair_reference.setEditText(current)

    def run_suite(self):
        if self.worker and self.worker.isRunning():
            return
        import uuid

        self.cancel_token = str(uuid.uuid4())
        options = {
            "serial": self.device_combo.currentData() or None,
            "modules": [key for key, box in self.module_checks.items() if box.isChecked()],
            "audio_consent": self.audio_consent.isChecked(),
            "include_logs": self.include_logs.isChecked(),
        }
        self.worker = DiagnosticsWorker(self.service, options, self.cancel_token, self)
        self.worker.progressed.connect(self._on_progress)
        self.worker.completed.connect(self._on_complete)
        self.worker.failed.connect(self._on_failed)
        self.run_button.setEnabled(False)
        self.cancel_button.setEnabled(True)
        self.progress.setValue(5)
        self.status_view.setPlainText("Running non-destructive diagnostics…")
        self.worker.start()

    def cancel_suite(self):
        if self.cancel_token:
            self.service.cancel(self.cancel_token)
            self.status_view.setPlainText("Cancellation requested; active read-only step will finish first.")

    def _on_progress(self, stage, percent):
        self.progress.setValue(percent)
        self.status_view.appendPlainText(f"{stage}: {percent}%")

    def _on_complete(self, result):
        self.render_session(result)
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)
        self.progress.setValue(100)

    def _on_failed(self, message):
        self.status_view.setPlainText("Diagnostic run failed: " + message)
        self.run_button.setEnabled(True)
        self.cancel_button.setEnabled(False)

    def render_session(self, result):
        self.current_session = result
        self.status_view.setPlainText(
            f"Session {result.get('id')} · {result.get('status')} · "
            f"{len(result.get('tests', []))} tests · {len(result.get('findings', []))} findings"
        )
        self.results_table.setRowCount(0)
        for index, test in enumerate(result.get("tests", [])):
            self.results_table.insertRow(index)
            evidence = "\n".join(
                f"{item['name']}={item.get('value')} [{item.get('status')}/{item.get('source')}]"
                for item in test.get("observed_evidence", [])
            )
            values = [test["module"], test["title"], test["status"], evidence]
            for column, value in enumerate(values):
                self.results_table.setItem(index, column, QTableWidgetItem(str(value)))
        self.findings_view.setPlainText(json.dumps(result.get("findings", []), indent=2, ensure_ascii=False))

    def add_observation(self):
        if not self.current_session:
            self.status_view.setPlainText("Run or select a diagnostic session first.")
            return
        text = self.observation_text.toPlainText()
        if not text.strip():
            self.status_view.setPlainText("Enter an observation before saving it.")
            return
        try:
            self.service.add_observation(
                self.current_session["id"], text, kind=self.observation_kind.currentText()
            )
            self.observation_text.clear()
            self.render_session(self.service.get_session(self.current_session["id"]))
        except Exception as exc:  # noqa: BLE001 - show errors without closing the UI
            self.status_view.setPlainText(f"Could not save observation: {exc}")

    def link_repair(self):
        if not self.current_session:
            self.status_view.setPlainText("Run or select a diagnostic session first.")
            return
        repair_id = self.repair_reference.currentData()
        if repair_id is None:
            self.status_view.setPlainText("Load or create a repair record first.")
            return
        try:
            self.render_session(self.service.link_session(self.current_session["id"], int(repair_id)))
        except Exception as exc:  # noqa: BLE001
            self.status_view.setPlainText(f"Could not link repair record: {exc}")

    def export_report(self, report_format):
        if not self.current_session:
            self.status_view.setPlainText("Run or select a diagnostic session first.")
            return
        try:
            artifact = self.service.export_report(self.current_session["id"], report_format)
            self.status_view.appendPlainText(f"Report saved: {artifact['path']}")
            self.render_session(self.service.get_session(self.current_session["id"]))
        except Exception as exc:  # noqa: BLE001
            self.status_view.setPlainText(f"Report export failed: {exc}")


class RepairWorker(QThread):
    """Runs a bounded repair service call off the UI thread."""

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, method, kwargs, parent=None):
        super().__init__(parent)
        self.method = method
        self.kwargs = kwargs

    def run(self):
        try:
            self.completed.emit(self.method(**self.kwargs))
        except Exception as exc:  # noqa: BLE001 - report errors to the UI thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class TechnicianWorkspaceTab(QWidget):
    """Phase 9 confirmation-bound repair workspace with explicit blocked states."""

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.service = RepairWorkspaceService(db_path)
        self.plan_id = None
        self.confirmation_id = None
        self.selected_step = None
        self.worker = None
        self.busy = False
        self.pending_label = ""
        self.operations = {}

        layout = QVBoxLayout(self)
        safety = QLabel(
            "Controlled repair workspace. Modifying actions are disabled unless the local service was started with "
            "PENROSE_REPAIR_ALLOW_MODIFYING=1. Every step requires a passed preflight, a typed confirmation and a "
            "redacted audit record. No bootloader, FRP, MDM or ownership bypass is available."
        )
        safety.setWordWrap(True)
        layout.addWidget(safety)

        self.policy_view = QPlainTextEdit()
        self.policy_view.setReadOnly(True)
        self.policy_view.setMaximumHeight(150)
        layout.addWidget(self.policy_view)

        selection = QHBoxLayout()
        self.record_combo = QComboBox()
        self.session_combo = QComboBox()
        self.serial_edit = QLineEdit()
        self.serial_edit.setPlaceholderText("Bench serial (stored only as mask + digest)")
        self.firmware_combo = QComboBox()
        self.partition_edit = QLineEdit()
        self.partition_edit.setPlaceholderText("Partition, e.g. boot")
        selection.addWidget(self.record_combo)
        selection.addWidget(self.session_combo)
        selection.addWidget(self.serial_edit)
        selection.addWidget(self.firmware_combo)
        selection.addWidget(self.partition_edit)
        layout.addLayout(selection)

        self.operation_group = QGroupBox("Allowed named operations")
        operation_layout = QHBoxLayout()
        self.operation_checks = {}
        self.operation_group.setLayout(operation_layout)
        layout.addWidget(self.operation_group)

        assertion_group = QGroupBox("Technician assertions")
        assertion_layout = QHBoxLayout()
        self.assertion_checks = {}
        for key, label_text in self.service.capabilities()["required_assertions"].items():
            checkbox = QCheckBox(label_text)
            self.assertion_checks[key] = checkbox
            assertion_layout.addWidget(checkbox)
        assertion_group.setLayout(assertion_layout)
        layout.addWidget(assertion_group)

        confirmation_row = QHBoxLayout()
        self.actor_edit = QLineEdit("local-technician")
        self.confirm_edit = QLineEdit()
        self.confirm_edit.setPlaceholderText("CONFIRM REPAIR <plan id>")
        self.warnings_check = QCheckBox("Warnings acknowledged")
        confirmation_row.addWidget(self.actor_edit)
        confirmation_row.addWidget(self.confirm_edit)
        confirmation_row.addWidget(self.warnings_check)
        layout.addLayout(confirmation_row)

        buttons = QHBoxLayout()
        self.refresh_button = QPushButton("Load state")
        self.refresh_button.clicked.connect(self.refresh_all)
        self.plan_button = QPushButton("Create plan")
        self.plan_button.clicked.connect(self.create_plan)
        self.preflight_button = QPushButton("Run preflight")
        self.preflight_button.clicked.connect(self.run_preflight)
        self.confirm_button = QPushButton("Record confirmation")
        self.confirm_button.clicked.connect(self.record_confirmation)
        self.execute_button = QPushButton("Execute confirmed plan")
        self.execute_button.clicked.connect(self.execute_plan)
        self.rollback_button = QPushButton("Attempt rollback")
        self.rollback_button.clicked.connect(self.attempt_rollback)
        for button in (
            self.refresh_button, self.plan_button, self.preflight_button,
            self.confirm_button, self.execute_button, self.rollback_button,
        ):
            buttons.addWidget(button)
        layout.addLayout(buttons)

        self.status_view = QPlainTextEdit()
        self.status_view.setReadOnly(True)
        self.status_view.setMaximumHeight(70)
        layout.addWidget(self.status_view)

        views = QHBoxLayout()
        self.plan_view = QPlainTextEdit()
        self.plan_view.setReadOnly(True)
        self.preflight_view = QPlainTextEdit()
        self.preflight_view.setReadOnly(True)
        self.confirmation_view = QPlainTextEdit()
        self.confirmation_view.setReadOnly(True)
        for view in (self.plan_view, self.preflight_view, self.confirmation_view):
            views.addWidget(view)
        layout.addLayout(views)

        self.steps_table = QTableWidget(0, 4)
        self.steps_table.setHorizontalHeaderLabels(["#", "Operation", "Status", "Actor"])
        self.steps_table.setSelectionBehavior(QAbstractItemView.SelectRows)
        self.steps_table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        self.steps_table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.steps_table.itemSelectionChanged.connect(self._select_step)
        layout.addWidget(self.steps_table)

        verification_row = QHBoxLayout()
        self.after_session_combo = QComboBox()
        self.verify_button = QPushButton("Run advisory verification")
        self.verify_button.clicked.connect(self.verify_plan)
        self.html_button = QPushButton("Export HTML report")
        self.html_button.clicked.connect(lambda: self.export_report("html"))
        self.pdf_button = QPushButton("Export PDF report")
        self.pdf_button.clicked.connect(lambda: self.export_report("pdf"))
        verification_row.addWidget(self.after_session_combo)
        verification_row.addWidget(self.verify_button)
        verification_row.addWidget(self.html_button)
        verification_row.addWidget(self.pdf_button)
        layout.addLayout(verification_row)

        self.verification_view = QPlainTextEdit()
        self.verification_view.setReadOnly(True)
        self.verification_view.setMaximumHeight(120)
        layout.addWidget(self.verification_view)
        self.reports_view = QPlainTextEdit()
        self.reports_view.setReadOnly(True)
        self.reports_view.setMaximumHeight(120)
        layout.addWidget(self.reports_view)

        self.refresh_all()
        self._sync_buttons()

    @staticmethod
    def _pretty(value):
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)

    def _set_status(self, text):
        self.status_view.setPlainText(text)

    @staticmethod
    def _fill_combo(combo, rows, value_key, label_fn, placeholder):
        current = combo.currentData()
        combo.clear()
        combo.addItem(placeholder, None)
        for row in rows:
            combo.addItem(label_fn(row), row[value_key])
        index = combo.findData(current)
        combo.setIndex(max(index, 0))

    def _sync_buttons(self):
        allowed = bool(self.service.capabilities()["modifying_allowed"])
        for button in (
            self.refresh_button, self.plan_button, self.preflight_button,
            self.confirm_button, self.verify_button, self.html_button, self.pdf_button,
        ):
            button.setEnabled(not self.busy and (button is self.refresh_button or bool(self.plan_id)))
        self.execute_button.setEnabled(
            not self.busy and allowed and bool(self.plan_id and self.confirmation_id)
        )
        self.rollback_button.setEnabled(
            not self.busy and allowed and bool(self.confirmation_id and self.selected_step)
        )
        if not allowed:
            self._set_status(
                "Modifying repair actions are blocked. Start the service with PENROSE_REPAIR_ALLOW_MODIFYING=1 "
                "only after reviewing warnings and confirming authorisation."
            )

    def refresh_all(self):
        try:
            capabilities = self.service.capabilities()
            self.policy_view.setPlainText(self._pretty({
                key: capabilities[key] for key in (
                    "modifying_allowed", "environment_flag", "tools", "minimum_battery_percent",
                    "required_assertions", "safety",
                )
            }))
            operations = {item["id"]: item for item in capabilities["operations"]}
            if set(operations) != set(self.operations):
                operation_layout = self.operation_group.layout()
                for checkbox in self.operation_checks.values():
                    operation_layout.removeWidget(checkbox)
                    checkbox.deleteLater()
                self.operation_checks.clear()
                for operation_id, item in operations.items():
                    if item["category"] != "modifying":
                        continue
                    checkbox = QCheckBox(f"{item['title']} [{item['risk']}]")
                    checkbox.setToolTip("\n".join(item["warnings"]))
                    self.operation_checks[operation_id] = checkbox
                    operation_layout.addWidget(checkbox)
            self.operations = operations

            records = self.service.diagnostics.list_repair_records(limit=100)
            sessions = self.service.diagnostics.list_sessions(limit=100)
            firmware = self.service.firmware.repository.list(limit=100)
            self._fill_combo(
                self.record_combo, records, "id",
                lambda row: f"{row['reference']} (#{row['id']})", "No repair record",
            )
            session_label = lambda row: f"#{row['id']} · {row['device_serial_masked']} · {row['status']}"
            self._fill_combo(self.session_combo, sessions, "id", session_label, "No diagnostic session")
            self._fill_combo(self.after_session_combo, sessions, "id", session_label, "No after session")
            self._fill_combo(
                self.firmware_combo, firmware, "id",
                lambda row: f"#{row['id']} · {row['exact_model']} · {row['package_format']}",
                "No firmware package",
            )
            plans = self.service.list_plans(limit=20)
            if plans:
                self._load_plan(plans[0]["id"])
            self._set_status("Workspace state loaded. Plan creation and execution remain technician-initiated.")
        except Exception as exc:  # noqa: BLE001 - UI must remain usable
            self._set_status(f"Could not load workspace state: {exc}")
        self._sync_buttons()

    def _load_plan(self, plan_id):
        detail = self.service.plan_detail(plan_id)
        if not detail:
            return
        self._render_detail(detail)

    def _render_detail(self, detail):
        self.plan_id = detail["plan"]["id"]
        active = next((item for item in detail["confirmations"] if item["status"] == "active"), None)
        self.confirmation_id = active["id"] if active else None
        self.confirm_edit.setPlaceholderText(f"CONFIRM REPAIR {self.plan_id}")
        self.plan_view.setPlainText(self._pretty(detail))
        self.preflight_view.setPlainText(
            self._pretty(detail["preflights"][0] if detail["preflights"] else {"status": "not run"})
        )
        self.confirmation_view.setPlainText(self._pretty(active or {}))
        self.reports_view.setPlainText(self._pretty(detail["reports"]))
        self.steps_table.setRowCount(0)
        for row_index, step in enumerate(detail["steps"]):
            self.steps_table.insertRow(row_index)
            for column, value in enumerate(
                (step["sequence"], step["operation_id"], step["status"], step["actor"])
            ):
                self.steps_table.setItem(row_index, column, QTableWidgetItem(str(value)))
        self._sync_buttons()

    def _select_step(self):
        rows = self.steps_table.selectionModel().selectedRows()
        if not rows:
            self.selected_step = None
        else:
            steps = self.service.list_steps(plan_id=self.plan_id)
            if rows[0].row() < len(steps):
                self.selected_step = steps[rows[0].row()]["id"]
        self._sync_buttons()

    def _assertions(self):
        return {key: checkbox.isChecked() for key, checkbox in self.assertion_checks.items()}

    def _serial(self):
        return self.serial_edit.text().strip()

    def _actor(self):
        return self.actor_edit.text().strip() or "local-technician"

    def _start(self, label, method, **kwargs):
        if self.worker and self.worker.isRunning():
            return
        self.pending_label = label
        self.busy = True
        self._sync_buttons()
        self._set_status(f"{label}…")
        self.worker = RepairWorker(method, kwargs, self)
        self.worker.completed.connect(self._on_complete)
        self.worker.failed.connect(self._on_failed)
        self.worker.start()

    def _on_complete(self, result):
        label = self.pending_label
        self.worker = None
        self.busy = False
        try:
            if label == "Create plan":
                self.plan_id = result["id"]
                self.confirm_edit.setText(f"CONFIRM REPAIR {self.plan_id}")
                self._load_plan(self.plan_id)
            elif label == "Preflight":
                self.preflight_view.setPlainText(self._pretty(result))
                self._load_plan(self.plan_id)
            elif label == "Record confirmation":
                self._load_plan(self.plan_id)
            elif label == "Execute confirmed plan":
                self._render_detail(result)
            elif label in {"Attempt rollback", "Advisory verification"} or label.startswith("Export "):
                self._load_plan(self.plan_id)
            if label == "Advisory verification":
                self.verification_view.setPlainText(self._pretty(result))
            self._set_status(f"{label} completed. Review redacted evidence below.")
        finally:
            self._sync_buttons()

    def _on_failed(self, message):
        self.worker = None
        self.busy = False
        self._set_status(f"Repair action failed: {message}")
        self._sync_buttons()

    def create_plan(self):
        actions = []
        for operation_id, checkbox in self.operation_checks.items():
            if checkbox.isChecked():
                actions.append({"operation_id": operation_id})
        if not actions:
            self._set_status("Select at least one allowed operation.")
            return
        if not self._serial():
            self._set_status("Enter the bench serial; it is persisted only as a mask and digest.")
            return
        firmware_id = self.firmware_combo.currentData()
        partition = self.partition_edit.text().strip() or None
        for action in actions:
            if self.operations[action["operation_id"]]["requires_partition"]:
                action["partition"] = partition
        self._start(
            "Create plan", self.service.create_plan,
            repair_record_id=self.record_combo.currentData(),
            diagnostic_session_id=self.session_combo.currentData(),
            serial=self._serial(), actions=actions,
            firmware_package_id=firmware_id, actor=self._actor(),
        )

    def run_preflight(self):
        if not self.plan_id:
            self._set_status("Create or select a repair plan first.")
            return
        self._start(
            "Preflight", self.service.run_preflight,
            plan_id=self.plan_id, serial=self._serial(),
            assertions=self._assertions(), actor=self._actor(),
        )

    def record_confirmation(self):
        if not self.plan_id:
            self._set_status("Create or select a repair plan first.")
            return
        self._start(
            "Record confirmation", self.service.record_confirmation,
            plan_id=self.plan_id, confirmation_text=self.confirm_edit.text(),
            warnings_acknowledged=self.warnings_check.isChecked(),
            assertions=self._assertions(), actor=self._actor(),
        )

    def execute_plan(self):
        if not self.plan_id or not self.confirmation_id:
            self._set_status("A passed preflight and active confirmation are required.")
            return
        self._start(
            "Execute confirmed plan", self.service.execute_plan,
            plan_id=self.plan_id, confirmation_id=self.confirmation_id,
            serial=self._serial(), actor=self._actor(),
        )

    def attempt_rollback(self):
        if not self.selected_step or not self.confirmation_id:
            self._set_status("Select an executed step and record an active confirmation first.")
            return
        self._start(
            "Attempt rollback", self.service.attempt_rollback,
            step_id=self.selected_step, confirmation_id=self.confirmation_id,
            serial=self._serial(), actor=self._actor(),
        )

    def verify_plan(self):
        if not self.plan_id:
            self._set_status("Create or select a repair plan first.")
            return
        after_session_id = self.after_session_combo.currentData()
        if not after_session_id:
            self._set_status("Select an after-repair diagnostic session first.")
            return
        self._start(
            "Advisory verification", self.service.verify_plan,
            plan_id=self.plan_id, after_session_id=after_session_id, actor=self._actor(),
        )

    def export_report(self, report_format):
        if not self.plan_id:
            self._set_status("Create or select a repair plan first.")
            return
        self._start(
            f"Export {report_format.upper()} report", self.service.export_report,
            plan_id=self.plan_id, report_format=report_format, actor=self._actor(),
        )


class QualityWorker(QThread):
    """Runs a bounded Phase 10 service call off the UI thread."""

    completed = Signal(object)
    failed = Signal(str)

    def __init__(self, service, method, kwargs, handler, parent=None):
        super().__init__(parent)
        self.service = service
        self.method = method
        self.kwargs = kwargs
        self.handler = handler

    def run(self):
        try:
            result = getattr(self.service, self.method)(**self.kwargs)
            self.completed.emit({"handler": self.handler, "result": result})
        except Exception as exc:  # noqa: BLE001 - report errors to the UI thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class QualityWorkspaceTab(QWidget):
    """Phase 10 QA, case intelligence, compliance and analytics workspace."""

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        from app.services.quality import QualityWorkspaceService

        self.service = QualityWorkspaceService(db_path)
        self.worker = None
        self.review_id = None
        self.case_id = None
        self.handlers = {
            "queue": self._show_queue,
            "review": self._show_review,
            "defects": self._show_defects,
            "cases": self._show_cases,
            "case": self._show_case,
            "similar": self._show_similar,
            "completeness": self._show_completeness,
            "timeline": self._show_timeline,
            "exports": self._show_exports,
            "metrics": self._show_metrics,
            "drilldown": self._show_drilldown,
            "action": self._show_action,
        }

        layout = QVBoxLayout(self)
        safety = QLabel(
            "Phase 10 is read-only QA, evidence search, compliance reporting and analytics. "
            "No device is modified. Similar cases are evidence-linked historical patterns, "
            "not confirmed diagnoses or guaranteed fixes. Personal data is redacted before storage or export."
        )
        safety.setWordWrap(True)
        layout.addWidget(safety)

        controls = QHBoxLayout()
        self.record_edit = QLineEdit()
        self.record_edit.setPlaceholderText("Repair record ID")
        self.review_edit = QLineEdit()
        self.review_edit.setPlaceholderText("QA review ID")
        self.case_edit = QLineEdit()
        self.case_edit.setPlaceholderText("Case ID")
        self.actor_edit = QLineEdit("local-technician")
        self.role_combo = QComboBox()
        self.role_combo.addItems(["technician", "qa_reviewer", "qa_lead", "compliance"])
        self.role_combo.setCurrentText("qa_reviewer")
        for widget in (self.record_edit, self.review_edit, self.case_edit,
                       self.actor_edit, self.role_combo):
            controls.addWidget(widget)
        layout.addLayout(controls)

        actions = QHBoxLayout()
        buttons = [
            ("Refresh", self._refresh), ("Create review", self._create_review),
            ("Load review", self._load_review), ("Start review", self._start_review),
            ("Signoff", self._signoff), ("Resolve defect", self._resolve_defect),
            ("Reopen", self._reopen), ("Override", self._override),
            ("Index case", self._index_case), ("Search cases", self._search_cases),
            ("Similar cases", self._similar_cases), ("Compliance", self._compliance),
            ("Audit timeline", self._timeline), ("Export package", self._export),
            ("Analytics", self._metrics),
        ]
        for label, callback in buttons:
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)

        form = QFormLayout()
        self.decision_combo = QComboBox()
        self.decision_combo.addItems(["qa_passed", "qa_failed", "qa_conditional"])
        self.justification_edit = QLineEdit()
        self.evidence_edit = QLineEdit()
        self.severity_combo = QComboBox()
        self.severity_combo.addItems(["low", "medium", "high", "critical"])
        self.corrective_edit = QLineEdit()
        self.redaction_check = QCheckBox("Redaction acknowledged for compliance export")
        form.addRow("Decision", self.decision_combo)
        form.addRow("Justification / reason", self.justification_edit)
        form.addRow("Evidence reference", self.evidence_edit)
        form.addRow("Severity", self.severity_combo)
        form.addRow("Corrective action", self.corrective_edit)
        form.addRow("", self.redaction_check)
        layout.addLayout(form)

        self.queue_table = QTableWidget(0, 4)
        self.queue_table.setHorizontalHeaderLabels(["Case", "Device", "Verification", "QA"])
        self.queue_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.queue_table.itemSelectionChanged.connect(self._queue_selected)
        self.defects_table = QTableWidget(0, 5)
        self.defects_table.setHorizontalHeaderLabels(["ID", "Case", "Severity", "Status", "Reason"])
        self.cases_table = QTableWidget(0, 5)
        self.cases_table.setHorizontalHeaderLabels(["Case", "Device", "Category", "Verification", "QA"])
        self.cases_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.cases_table.itemSelectionChanged.connect(self._case_selected)
        self.tables = QHBoxLayout()
        for table in (self.queue_table, self.defects_table, self.cases_table):
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.tables.addWidget(table)
        layout.addLayout(self.tables)

        self.review_view = QPlainTextEdit()
        self.review_view.setReadOnly(True)
        self.review_view.setPlaceholderText("QA review detail and checklist results")
        self.detail_view = QPlainTextEdit()
        self.detail_view.setReadOnly(True)
        self.detail_view.setPlaceholderText("Case detail, similar cases and compliance timeline")
        self.analytics_view = QPlainTextEdit()
        self.analytics_view.setReadOnly(True)
        self.analytics_view.setPlaceholderText("Operational analytics and integrity manifest")
        views = QHBoxLayout()
        for view in (self.review_view, self.detail_view, self.analytics_view):
            view.setMaximumHeight(300)
            views.addWidget(view)
        layout.addLayout(views)

        self.status_view = QPlainTextEdit()
        self.status_view.setReadOnly(True)
        self.status_view.setMaximumHeight(80)
        self.status_view.setPlainText("Ready. Refresh to load evidence-derived records.")
        layout.addWidget(self.status_view)
        self._refresh()

    # ------------------------------------------------------------------ helpers
    def _actor(self):
        return self.actor_edit.text().strip() or "local-technician"

    def _role(self):
        return self.role_combo.currentText()

    def _record_id(self):
        try:
            return int(self.record_edit.text().strip())
        except ValueError:
            self.status_view.setPlainText("Enter a valid repair record ID.")
            return None

    def _selected_id(self, table):
        items = table.selectedItems()
        if not items or not items[0].text():
            return None
        try:
            return int(items[0].text().split("#")[-1].strip("()"))
        except ValueError:
            return None

    def _run(self, method, kwargs, handler):
        if self.worker and self.worker.isRunning():
            self.status_view.setPlainText("A quality operation is already running.")
            return
        self.status_view.setPlainText(f"Running {method}…")
        self.worker = QualityWorker(self.service, method, kwargs, handler, self)
        self.worker.completed.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _on_done(self, payload):
        self.handlers[payload["handler"]](payload["result"])

    def _on_fail(self, message):
        self.status_view.setPlainText(f"Quality operation failed: {message}")

    def _fill(self, table, rows):
        table.setRowCount(len(rows))
        for row_index, values in enumerate(rows):
            for column, value in enumerate(values):
                table.setItem(row_index, column, QTableWidgetItem("" if value is None else str(value)))

    def _show_action(self, result):
        self.status_view.setPlainText("Operation completed and appended to the quality audit trail.")
        self.review_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:12000])

    # ------------------------------------------------------------------ handlers
    def _show_queue(self, result):
        cases = result.get("cases") or []
        self._fill(self.queue_table, [
            [row.get("reference"), row.get("device"), row.get("verification_verdict"), row.get("qa_status")]
            for row in cases
        ])
        self.queue_ids = [row.get("qa_review_id") or row.get("repair_record_id") for row in cases]
        self.status_view.setPlainText(result.get("message") or f"QA queue loaded: {result.get('count')} case(s).")

    def _show_review(self, result):
        if not result:
            self.status_view.setPlainText("QA review was not found.")
            return
        self.review_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(
            f"QA review loaded. Checklist: {(result.get('checklist_status') or {}).get('status')}."
        )

    def _show_defects(self, result):
        self._fill(self.defects_table, [
            [row.get("id"), row.get("repair_record_id"), row.get("severity"),
             row.get("status"), row.get("reason")]
            for row in (result or [])
        ])
        self.status_view.setPlainText(f"Defects loaded: {len(result or [])}.")

    def _show_cases(self, result):
        cases = result.get("cases") or []
        self._fill(self.cases_table, [
            [row.get("reference"), row.get("model") or row.get("manufacturer"),
             row.get("category"), row.get("verification_outcome"), row.get("qa_outcome")]
            for row in cases
        ])
        self.case_ids = [row.get("id") for row in cases]
        self.status_view.setPlainText(result.get("message") or f"Cases loaded: {len(cases)}.")

    def _show_case(self, result):
        if not result:
            self.status_view.setPlainText("Case was not found.")
            return
        self.detail_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText("Case detail loaded. Historical patterns are labelled, not diagnoses.")

    def _show_similar(self, result):
        if not result:
            self.status_view.setPlainText("Case was not found.")
            return
        self.detail_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(
            result.get("message") or f"Similar cases loaded: {len(result.get('suggestions') or [])}."
        )

    def _show_completeness(self, result):
        if not result:
            self.status_view.setPlainText("Repair record was not found.")
            return
        self.detail_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(f"Completeness: {result.get('overall')}.")

    def _show_timeline(self, result):
        if not result:
            return
        self.analytics_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(f"Audit timeline loaded: {result.get('record_count')} event(s).")

    def _show_exports(self, result):
        self.analytics_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(f"Compliance exports loaded: {len(result or [])}.")

    def _show_metrics(self, result):
        self.analytics_view.setPlainText(json.dumps(result, indent=2, ensure_ascii=False, default=str)[:20000])
        self.status_view.setPlainText(result.get("message") or f"Analytics scope: {result.get('scope', {}).get('record_count')} case(s).")

    def _show_drilldown(self, result):
        cases = result.get("cases") or []
        self._fill(self.cases_table, [
            [row.get("reference"), row.get("device"), row.get("status"), row.get("created_at"), ""]
            for row in cases
        ])
        self.status_view.setPlainText(result.get("message") or f"Drill-down loaded: {len(cases)} case(s).")

    # ------------------------------------------------------------------- actions
    def _refresh(self):
        self._run("qa_queue", {}, "queue")

    def _queue_selected(self):
        row = self.queue_table.currentRow()
        if row >= 0 and getattr(self, "queue_ids", None):
            self.review_edit.setText(str(self.queue_ids[row]))
            self._load_review()

    def _load_review(self):
        try:
            review_id = int(self.review_edit.text().strip())
        except ValueError:
            self.status_view.setPlainText("Enter a valid QA review ID.")
            return
        self.review_id = review_id
        self._run("get_review", {"review_id": review_id}, "review")

    def _create_review(self):
        record_id = self._record_id()
        if not record_id:
            return
        self._run("create_review", {
            "repair_record_id": record_id,
            "notes": self.justification_edit.text().strip() or None,
            "actor": self._actor(), "role": self._role(),
        }, "action")

    def _resolve_defect(self):
        defect_id = self._selected_id(self.defects_table)
        if not defect_id:
            self.status_view.setPlainText("Select an open defect to resolve.")
            return
        self._run("resolve_defect", {
            "defect_id": defect_id, "actor": self._actor(), "role": self._role(),
            "note": "Resolved from QA workspace.",
        }, "action")

    def _defect_kwargs(self):
        return {
            "reason": self.justification_edit.text().strip() or "QA defect recorded from desktop workspace.",
            "severity": self.severity_combo.currentText(),
            "corrective_action": self.corrective_edit.text().strip() or "Technician to review and correct the case.",
            "evidence_ref": self.evidence_edit.text().strip() or None,
            "actor": self._actor(),
            "role": self._role(),
        }

    def _start_review(self):
        if not self.review_id:
            self.status_view.setPlainText("Load a QA review first.")
            return
        self._run("start_review", {"review_id": self.review_id, "actor": self._actor(),
                                   "role": self._role()}, "action")

    def _signoff(self):
        if not self.review_id:
            self.status_view.setPlainText("Load a QA review first.")
            return
        kwargs = {
            "review_id": self.review_id,
            "decision": self.decision_combo.currentText(),
            "justification": self.justification_edit.text().strip() or None,
            "evidence_ref": self.evidence_edit.text().strip() or None,
            "actor": self._actor(), "role": self._role(),
        }
        if kwargs["decision"] in {"qa_failed", "qa_conditional"}:
            kwargs["defect"] = self._defect_kwargs()
        self._run("signoff", kwargs, "action")

    def _reopen(self):
        if not self.review_id:
            self.status_view.setPlainText("Load a QA review first.")
            return
        self._run("reopen", {"review_id": self.review_id, **self._defect_kwargs()}, "action")

    def _override(self):
        if not self.review_id:
            self.status_view.setPlainText("Load a QA review first.")
            return
        if not self.justification_edit.text().strip():
            self.status_view.setPlainText("An explicit override justification is required.")
            return
        self._run("override", {
            "review_id": self.review_id,
            "new_status": self.decision_combo.currentText(),
            "justification": self.justification_edit.text().strip(),
            "evidence_ref": self.evidence_edit.text().strip() or None,
            "actor": self._actor(), "role": "qa_lead",
        }, "action")

    def _index_case(self):
        record_id = self._record_id()
        if record_id:
            self._run("index_case", {"repair_record_id": record_id, "actor": self._actor(),
                                     "role": self._role()}, "action")

    def _search_cases(self):
        self._run("search_cases", {"limit": 50}, "cases")

    def _case_selected(self):
        row = self.cases_table.currentRow()
        if row >= 0 and getattr(self, "case_ids", None):
            self.case_edit.setText(str(self.case_ids[row]))
            self.case_id = self.case_ids[row]
            self._run("get_case", {"case_id": self.case_id}, "case")

    def _similar_cases(self):
        if not self.case_id:
            self.status_view.setPlainText("Select an indexed case first.")
            return
        self._run("similar_cases", {"case_id": self.case_id}, "similar")

    def _compliance(self):
        record_id = self._record_id()
        if not record_id:
            return
        self._run("completeness", {"repair_record_id": record_id}, "completeness")

    def _timeline(self):
        record_id = self._record_id()
        if record_id:
            self._run("audit_timeline", {"repair_record_id": record_id}, "timeline")

    def _export(self):
        record_id = self._record_id()
        if not record_id or not self.redaction_check.isChecked():
            self.status_view.setPlainText("Enter a case ID and confirm redaction acknowledgement.")
            return
        self._run("export_package", {
            "scope_type": "case", "scope_value": str(record_id),
            "formats": ["html", "pdf", "json", "csv"],
            "actor": self._actor(), "role": "compliance",
            "redaction_acknowledged": True,
        }, "action")

    def _metrics(self):
        self._run("metrics", {}, "metrics")


class AdminWorker(QualityWorker):
    """Runs Phase 11 security service calls off the UI thread."""


class SecurityAdminTab(QWidget):
    """Phase 11 local authentication, RBAC, settings, backup and audit workspace."""

    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        from app.services.security import SecurityWorkspaceService

        self.service = SecurityWorkspaceService(db_path)
        self.worker = None
        self.token = None
        self.selected_backup = None
        self.permission_buttons = {}
        self.handlers = {
            "auth": self._show_auth,
            "session": self._show_session,
            "logout": self._show_logout,
            "password": self._show_password,
            "users": self._show_users,
            "roles": self._show_roles,
            "settings": self._show_settings,
            "secrets": self._show_secrets,
            "health": self._show_health,
            "backups": self._show_backups,
            "audit": self._show_audit,
            "action": self._show_action,
            "user_action": self._user_action,
            "role_action": self._role_action,
            "setting_action": self._setting_action,
            "backup_action": self._backup_action,
            "restore": self._restore_action,
        }

        root = QVBoxLayout(self)
        safety = QLabel(
            "Phase 11 administration is local-only. Authentication, server-side RBAC and an "
            "append-only audit chain protect security actions. Backups and restores never "
            "modify a device; no IMEI, carrier or stealth tracking exists."
        )
        safety.setWordWrap(True)
        root.addWidget(safety)

        self.status_view = QPlainTextEdit()
        self.status_view.setReadOnly(True)
        self.status_view.setMaximumHeight(90)
        self.status_view.setPlaceholderText("Security action status")
        root.addWidget(self.status_view)

        self.subtabs = QTabWidget()
        root.addWidget(self.subtabs)
        self.subtabs.addTab(self._session_panel(), "Session")
        self.subtabs.addTab(self._access_panel(), "Users & Roles")
        self.subtabs.addTab(self._settings_panel(), "Settings & Health")
        self.subtabs.addTab(self._backup_panel(), "Backups")
        self.subtabs.addTab(self._audit_panel(), "Audit")
        self._apply_permissions()
        self._refresh_status()

    # ---------------------------------------------------------------- panels
    def _add_button(self, layout, label, callback, permission=None):
        """Create an action button and remember its required permission."""
        button = QPushButton(label)
        button.clicked.connect(callback)
        if permission:
            button.setEnabled(False)
            button.setToolTip(f"Requires {permission} permission")
            self.permission_buttons.setdefault(permission, []).append(button)
        layout.addWidget(button)
        return button

    def _session_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        form = QFormLayout()
        self.admin_user_edit = QLineEdit()
        self.admin_pass_edit = QLineEdit()
        self.admin_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.admin_new_pass_edit = QLineEdit()
        self.admin_new_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("Username", self.admin_user_edit)
        form.addRow("Password", self.admin_pass_edit)
        form.addRow("New password", self.admin_new_pass_edit)
        layout.addLayout(form)
        actions = QHBoxLayout()
        for label, callback in (
            ("Refresh status", self._refresh_status),
            ("Bootstrap admin", self._bootstrap),
            ("Sign in", self._login),
            ("Sign out", self._logout),
            ("Change password", self._change_password),
        ):
            button = QPushButton(label)
            button.clicked.connect(callback)
            actions.addWidget(button)
        layout.addLayout(actions)
        self.auth_view = QPlainTextEdit()
        self.auth_view.setReadOnly(True)
        layout.addWidget(self.auth_view)
        self.identity_view = QPlainTextEdit()
        self.identity_view.setReadOnly(True)
        self.identity_view.setMaximumHeight(60)
        self.identity_view.setPlaceholderText("Current user and role")
        layout.addWidget(self.identity_view)
        layout.addStretch()
        return panel

    def _access_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.users_table = QTableWidget(0, 5)
        self.users_table.setHorizontalHeaderLabels(
            ["ID", "Username", "Role", "Active", "Last login"]
        )
        self.users_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.users_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.users_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.users_table.itemSelectionChanged.connect(self._user_selected)
        layout.addWidget(self.users_table)

        form = QFormLayout()
        self.new_user_edit = QLineEdit()
        self.new_user_pass_edit = QLineEdit()
        self.new_user_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        self.new_user_role_combo = QComboBox()
        self.target_role_combo = QComboBox()
        self.target_user_edit = QLineEdit()
        self.target_user_edit.setPlaceholderText("User ID")
        self.reset_user_edit = QLineEdit()
        self.reset_user_edit.setPlaceholderText("User ID")
        self.reset_pass_edit = QLineEdit()
        self.reset_pass_edit.setEchoMode(QLineEdit.EchoMode.Password)
        form.addRow("New username", self.new_user_edit)
        form.addRow("New password", self.new_user_pass_edit)
        form.addRow("New role", self.new_user_role_combo)
        form.addRow("Target user ID", self.target_user_edit)
        form.addRow("Target role", self.target_role_combo)
        form.addRow("Reset user ID", self.reset_user_edit)
        form.addRow("Reset password", self.reset_pass_edit)
        layout.addLayout(form)

        perm_form = QFormLayout()
        self.perm_role_edit = QLineEdit()
        self.perm_name_edit = QLineEdit()
        self.perm_enabled_check = QCheckBox("Permission enabled")
        self.perm_enabled_check.setChecked(True)
        perm_form.addRow("Role", self.perm_role_edit)
        perm_form.addRow("Permission", self.perm_name_edit)
        perm_form.addRow("", self.perm_enabled_check)
        layout.addLayout(perm_form)

        actions = QHBoxLayout()
        self._add_button(actions, "Refresh users", self._refresh_users, "user.view")
        self._add_button(actions, "Create user", self._create_user, "user.manage")
        self._add_button(actions, "Set role", self._set_role, "user.manage")
        self._add_button(actions, "Disable", lambda: self._set_active(False), "user.manage")
        self._add_button(actions, "Enable", lambda: self._set_active(True), "user.manage")
        self._add_button(actions, "Reset password", self._reset_password, "user.manage")
        self._add_button(actions, "Refresh roles", self._refresh_roles, "user.view")
        self._add_button(actions, "Update permission", self._set_permission, "user.manage")
        layout.addLayout(actions)

        self.roles_view = QPlainTextEdit()
        self.roles_view.setReadOnly(True)
        layout.addWidget(self.roles_view)
        return panel

    def _settings_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        form = QFormLayout()
        self.setting_key_edit = QLineEdit()
        self.setting_value_edit = QLineEdit()
        form.addRow("Setting key", self.setting_key_edit)
        form.addRow("Value", self.setting_value_edit)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self._add_button(actions, "Refresh settings", self._refresh_settings, "settings.view")
        self._add_button(actions, "Update setting", self._set_setting, "settings.write")
        self._add_button(actions, "Secret status", self._refresh_secrets, "settings.view")
        self._add_button(actions, "Health check", self._health, "settings.view")
        self._add_button(actions, "Support bundle", self._support_bundle, "support.bundle")
        layout.addLayout(actions)
        views = QHBoxLayout()
        self.settings_view = QPlainTextEdit()
        self.settings_view.setReadOnly(True)
        self.secrets_view = QPlainTextEdit()
        self.secrets_view.setReadOnly(True)
        self.health_view = QPlainTextEdit()
        self.health_view.setReadOnly(True)
        for view in (self.settings_view, self.secrets_view, self.health_view):
            views.addWidget(view)
        layout.addLayout(views)
        return panel

    def _backup_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        self.backups_table = QTableWidget(0, 4)
        self.backups_table.setHorizontalHeaderLabels(
            ["ID", "Created", "Status", "DB version"]
        )
        self.backups_table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.backups_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.backups_table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.backups_table.itemSelectionChanged.connect(self._backup_selected)
        layout.addWidget(self.backups_table)

        form = QFormLayout()
        self.backup_label_edit = QLineEdit()
        self.backup_confirm_check = QCheckBox("I explicitly confirm restore of the selected backup")
        form.addRow("Label", self.backup_label_edit)
        form.addRow("", self.backup_confirm_check)
        layout.addLayout(form)
        actions = QHBoxLayout()
        self._add_button(actions, "Refresh backups", self._refresh_backups, "backup.view")
        self._add_button(actions, "Create backup", self._create_backup, "backup.create")
        self._add_button(actions, "Validate", self._validate_backup, "backup.validate")
        self._add_button(actions, "Restore", self._restore_backup, "backup.restore")
        layout.addLayout(actions)
        self.backup_status_view = QPlainTextEdit()
        self.backup_status_view.setReadOnly(True)
        self.backup_status_view.setMaximumHeight(120)
        layout.addWidget(self.backup_status_view)
        return panel

    def _audit_panel(self):
        panel = QWidget()
        layout = QVBoxLayout(panel)
        actions = QHBoxLayout()
        self._add_button(actions, "Load recent events", self._audit_events, "audit.view")
        self._add_button(actions, "Verify hash chain", self._verify_audit, "audit.view")
        self._add_button(actions, "Refresh status", self._refresh_status)
        layout.addLayout(actions)
        self.audit_view = QPlainTextEdit()
        self.audit_view.setReadOnly(True)
        layout.addWidget(self.audit_view)
        return panel

    # ---------------------------------------------------------------- helpers
    @staticmethod
    def _json(value):
        return json.dumps(value, indent=2, ensure_ascii=False, default=str)

    def _identity(self):
        return self.service.resolve(token=self.token, allow_legacy=False)

    def _apply_permissions(self):
        """Reflect the session's effective permissions in admin controls."""
        identity = None
        try:
            identity = self.service.permissions(token=self.token, allow_legacy=False)
        except PermissionError:
            pass
        perms = set((identity or {}).get("permissions", []))
        for permission, buttons in self.permission_buttons.items():
            for button in buttons:
                button.setEnabled(permission in perms)
        self.identity_view.setPlainText(
            f"Signed in as {identity['actor']} ({identity['role']})"
            if identity else "Session: not authenticated"
        )
        return identity

    def _deny(self, error):
        self.status_view.setPlainText(f"Access denied: {error}")

    def _run(self, method, kwargs, handler):
        if self.worker and self.worker.isRunning():
            self.status_view.setPlainText("A security operation is already running.")
            return
        self.status_view.setPlainText(f"Running {method}…")
        self.worker = AdminWorker(self.service, method, kwargs, handler, self)
        self.worker.completed.connect(self._on_done)
        self.worker.failed.connect(self._on_fail)
        self.worker.start()

    def _run_read(self, method, kwargs, handler):
        try:
            self._identity()
        except PermissionError as exc:
            return self._deny(exc)
        self._run(method, kwargs, handler)

    def _run_admin(self, method, kwargs, handler):
        try:
            identity = self._identity()
        except PermissionError as exc:
            return self._deny(exc)
        options = dict(kwargs)
        options["actor"] = identity["actor"]
        options["actor_role"] = identity["role"]
        self._run(method, options, handler)

    def _int_value(self, text, label):
        try:
            return int(text.strip())
        except (ValueError, AttributeError):
            self.status_view.setPlainText(f"Enter a valid {label}.")
            return None

    def _on_done(self, payload):
        self.handlers[payload["handler"]](payload["result"])

    def _on_fail(self, message):
        if "session is invalid" in str(message).lower() or "authentication is required" in str(message).lower():
            self.token = None
            self._apply_permissions()
        self.status_view.setPlainText(f"Failed: {message}")

    # ---------------------------------------------------------------- refresh
    def _refresh_status(self):
        self._run("auth_status", {}, "auth")

    def _refresh_users(self):
        self._run_read("list_users", {}, "users")

    def _refresh_roles(self):
        self._run_read("list_roles", {}, "roles")

    def _refresh_settings(self):
        self._run_read("list_settings", {}, "settings")

    def _refresh_secrets(self):
        self._run_read("secret_status", {}, "secrets")

    def _health(self):
        self._run_read("health", {}, "health")

    def _refresh_backups(self):
        self._run_read("list_backups", {}, "backups")

    def _audit_events(self):
        self._run_read("audit_events", {"limit": 200}, "audit")

    def _verify_audit(self):
        self._run_read("verify_audit", {}, "audit")

    # ---------------------------------------------------------------- session
    def _bootstrap(self):
        self._run("bootstrap_admin", {
            "username": self.admin_user_edit.text().strip(),
            "password": self.admin_pass_edit.text(),
            "display_name": "Local Administrator",
        }, "session")

    def _login(self):
        self._run("login", {
            "username": self.admin_user_edit.text().strip(),
            "password": self.admin_pass_edit.text(),
        }, "session")

    def _logout(self):
        if not self.token:
            return self.status_view.setPlainText("No active session.")
        self._run("logout", {"token": self.token}, "logout")

    def _change_password(self):
        if not self.token:
            return self.status_view.setPlainText("Sign in before changing a password.")
        self._run("change_password", {
            "token": self.token,
            "current_password": self.admin_pass_edit.text(),
            "new_password": self.admin_new_pass_edit.text(),
        }, "password")

    # ------------------------------------------------------------------ users
    def _create_user(self):
        self._run_admin("create_user", {
            "username": self.new_user_edit.text().strip(),
            "password": self.new_user_pass_edit.text(),
            "role": self.new_user_role_combo.currentText(),
        }, "user_action")

    def _set_role(self):
        user_id = self._int_value(self.target_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("set_user_role", {
            "user_id": user_id,
            "new_role": self.target_role_combo.currentText(),
        }, "user_action")

    def _set_active(self, is_active):
        user_id = self._int_value(self.target_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("set_user_active", {
            "user_id": user_id, "is_active": is_active,
        }, "user_action")

    def _reset_password(self):
        user_id = self._int_value(self.reset_user_edit.text(), "user ID")
        if user_id is None:
            return
        self._run_admin("reset_user_password", {
            "user_id": user_id,
            "new_password": self.reset_pass_edit.text(),
        }, "user_action")

    def _set_permission(self):
        self._run_admin("set_role_permission", {
            "role": self.perm_role_edit.text().strip(),
            "permission": self.perm_name_edit.text().strip(),
            "enabled": self.perm_enabled_check.isChecked(),
        }, "role_action")

    # --------------------------------------------------------------- settings
    def _set_setting(self):
        raw = self.setting_value_edit.text()
        value = raw
        if raw.lower() == "true":
            value = True
        elif raw.lower() == "false":
            value = False
        elif raw and raw.replace(".", "", 1).isdigit():
            value = float(raw) if "." in raw else int(raw)
        self._run_admin("set_setting", {
            "key": self.setting_key_edit.text().strip(), "value": value,
        }, "setting_action")

    def _support_bundle(self):
        self._run_admin("support_bundle", {}, "setting_action")

    # ---------------------------------------------------------------- backups
    def _create_backup(self):
        self._run_admin("create_backup", {
            "label": self.backup_label_edit.text().strip(),
        }, "backup_action")

    def _validate_backup(self):
        if self.selected_backup is None:
            return self.status_view.setPlainText("Select a backup first.")
        self._run_admin("validate_backup", {
            "backup_id": self.selected_backup,
        }, "backup_action")

    def _restore_backup(self):
        if self.selected_backup is None:
            return self.status_view.setPlainText("Select a backup first.")
        if not self.backup_confirm_check.isChecked():
            return self.status_view.setPlainText(
                "Restore blocked: explicit confirmation is required."
            )
        self._run_admin("restore_backup", {
            "backup_id": self.selected_backup, "confirm": True,
        }, "restore")

    # ----------------------------------------------------------------- events
    def _user_selected(self):
        selected = self.users_table.selectionModel().selectedRows()
        if not selected:
            return
        row = selected[0].row()
        user_id = self.users_table.item(row, 0).text()
        role = self.users_table.item(row, 2).text()
        self.target_user_edit.setText(user_id)
        self.reset_user_edit.setText(user_id)
        index = self.target_role_combo.findText(role)
        if index >= 0:
            self.target_role_combo.setCurrentIndex(index)

    def _backup_selected(self):
        selected = self.backups_table.selectionModel().selectedRows()
        if not selected:
            return
        try:
            self.selected_backup = int(self.backups_table.item(selected[0].row(), 0).text())
        except (ValueError, AttributeError):
            self.selected_backup = None

    def _show_auth(self, result):
        self.auth_view.setPlainText(self._json(result))
        self._apply_permissions()
        self.status_view.setPlainText(f"Authentication status: {result['status']}.")

    def _show_session(self, result):
        self.token = result.get("token") or self.token
        safe = {key: value for key, value in result.items() if key != "token"}
        self.auth_view.setPlainText(self._json(safe))
        self.status_view.setPlainText(
            "Signed in. Session token held in memory only." if result.get("token")
            else self._json(result)
        )
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_users)
        QTimer.singleShot(0, self._refresh_roles)

    def _show_logout(self, result):
        self.token = None
        self.auth_view.setPlainText(self._json(result))
        self.status_view.setPlainText("Signed out; local session cleared.")
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_status)

    def _show_password(self, result):
        self.token = None
        self.auth_view.setPlainText(self._json(result))
        self.status_view.setPlainText(
            f"Password changed; {result.get('sessions_invalidated', 0)} session(s) invalidated."
        )
        self._apply_permissions()
        QTimer.singleShot(0, self._refresh_status)

    def _show_users(self, rows):
        self.users_table.setRowCount(0)
        for index, row in enumerate(rows):
            self.users_table.insertRow(index)
            values = [
                row["id"], row["username"], row["role"],
                "yes" if row["is_active"] else "no", row.get("last_login_at") or "never",
            ]
            for column, value in enumerate(values):
                self.users_table.setItem(index, column, QTableWidgetItem(str(value)))
        self.status_view.setPlainText(f"Loaded {len(rows)} local user(s).")

    def _show_roles(self, rows):
        self.roles_view.setPlainText(self._json(rows))
        for combo in (self.new_user_role_combo, self.target_role_combo):
            current = combo.currentText()
            combo.clear()
            combo.addItems([row["role"] for row in rows])
            index = combo.findText(current)
            if index >= 0:
                combo.setCurrentIndex(index)

    def _show_settings(self, rows):
        self.settings_view.setPlainText(self._json(rows))
        self.status_view.setPlainText(f"Loaded {len(rows)} setting(s); secret values stay masked.")

    def _show_secrets(self, rows):
        self.secrets_view.setPlainText(self._json(rows))

    def _show_health(self, data):
        self.health_view.setPlainText(self._json(data))
        self.status_view.setPlainText(f"Deployment readiness: {data['status']}.")

    def _show_backups(self, rows):
        self.backups_table.setRowCount(0)
        for index, row in enumerate(rows):
            self.backups_table.insertRow(index)
            values = [row["id"], row["created_at"], row["status"], row["db_version"]]
            for column, value in enumerate(values):
                self.backups_table.setItem(index, column, QTableWidgetItem(str(value)))
        self.backup_status_view.setPlainText(f"Loaded {len(rows)} backup record(s).")

    def _show_audit(self, data):
        self.audit_view.setPlainText(self._json(data))
        if isinstance(data, dict) and "status" in data:
            self.status_view.setPlainText(f"Audit chain: {data['status']}.")

    def _show_action(self, result):
        self.status_view.setPlainText(self._json(result))

    def _user_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_users)

    def _role_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_roles)

    def _setting_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_settings)

    def _backup_action(self, result):
        self._show_action(result)
        QTimer.singleShot(0, self._refresh_backups)

    def _restore_action(self, result):
        self._show_action(result)
        self.backup_confirm_check.setChecked(False)
        self.token = None
        self.backup_status_view.setPlainText(self._json(result))
        QTimer.singleShot(0, self._refresh_status)


class PenroseMainWindow(QMainWindow):
    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.setWindowTitle("Penrose Mobile Service Lab — Phase 11")
        self.resize(1280, 820)

        self.tabs = QTabWidget()
        self.diagnostics = DeviceDiagnosticsTab()
        self.firmware = FirmwareWorkspace(db_path)
        self.hardware_diagnostics = HardwareDiagnosticsTab(db_path)
        self.repair = TechnicianWorkspaceTab(db_path)
        self.quality = QualityWorkspaceTab(db_path)
        self.security_admin = SecurityAdminTab(db_path)
        self.tabs.addTab(self.diagnostics, "Android Diagnostics")
        self.tabs.addTab(self.hardware_diagnostics, "Hardware Diagnostics")
        self.tabs.addTab(self.firmware, "Firmware Workspace")
        self.tabs.addTab(self.repair, "Technician Workspace")
        self.tabs.addTab(self.quality, "QA & Compliance")
        self.tabs.addTab(self.security_admin, "Administration")
        self.setCentralWidget(self.tabs)

        self.diagnostics.device_table.itemSelectionChanged.connect(self._sync_device)
        self.tabs.currentChanged.connect(self._sync_device)

    def _sync_device(self):
        self.firmware.set_device_report(self.diagnostics.selected_report())
