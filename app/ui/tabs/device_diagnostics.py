"""Android diagnostics tab and its background worker."""

import json

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.engines.android_diagnostics.engine import AndroidDiagnosticEngine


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
