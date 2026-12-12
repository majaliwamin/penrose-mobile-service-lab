"""Hardware diagnostics tab and repair worker."""

import json

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.diagnostics import DiagnosticsWorkspaceService
from app.ui.tabs.device_diagnostics import DiagnosticsWorker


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
