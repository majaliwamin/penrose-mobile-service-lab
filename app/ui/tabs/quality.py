"""QA, compliance and case-intelligence tab."""

import json

from PySide6.QtCore import QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QFormLayout,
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
