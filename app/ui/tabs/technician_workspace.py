"""Controlled repair technician workspace tab."""

import json

from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.services.repair import RepairWorkspaceService
from app.ui.tabs.hardware_diagnostics import RepairWorker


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
