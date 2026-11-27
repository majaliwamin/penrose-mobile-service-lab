"""PySide6 Firmware Workspace (Phase 7).

All long-running firmware work is executed in a QThread so the UI remains
responsive. The workspace never flashes, unlocks or modifies a device.
"""

import json

from PySide6.QtCore import QObject, QThread, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFileDialog,
    QFormLayout,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QLineEdit,
    QPlainTextEdit,
    QProgressBar,
    QPushButton,
    QTableWidget,
    QTableWidgetItem,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from app.models.firmware import FirmwareFormat, SourceClassification
from app.services.firmware.workspace import FirmwareWorkspaceService


class ImportWorker(QObject):
    finished = Signal(object)
    failed = Signal(str)

    def __init__(self, service, path, source_url, classification, expected_hash):
        super().__init__()
        self.service = service
        self.path = path
        self.source_url = source_url
        self.classification = classification
        self.expected_hash = expected_hash

    def run(self):
        try:
            report = self.service.import_file(
                self.path,
                source_url=self.source_url or None,
                source_classification=self.classification,
                expected_sha256=self.expected_hash or None,
            )
            self.finished.emit(report)
        except Exception as exc:  # noqa: BLE001 - report any worker failure to the UI thread
            self.failed.emit(f"{type(exc).__name__}: {exc}")


class FirmwareWorkspace(QWidget):
    def __init__(self, db_path=None, parent=None):
        super().__init__(parent)
        self.service = FirmwareWorkspaceService(db_path)
        self.device_report = None
        self._thread = None
        self._worker = None
        self._build_ui()
        self.refresh_all()

    def _build_ui(self):
        outer = QVBoxLayout(self)
        title = QLabel("Firmware Intelligence & Repository")
        title.setStyleSheet("font-size: 18px; font-weight: 600;")
        outer.addWidget(title)

        self.tabs = QTabWidget()
        outer.addWidget(self.tabs)
        self.tabs.addTab(self._overview_tab(), "Overview")
        self.tabs.addTab(self._repository_tab(), "Repository")
        self.tabs.addTab(self._inspector_tab(), "Firmware Inspector")
        self.tabs.addTab(self._import_tab(), "Import Firmware")

        notice = QLabel(
            "Analysis only. This workspace never flashes, unlocks or modifies a device. "
            "A calculated SHA-256 does not establish authenticity."
        )
        notice.setWordWrap(True)
        notice.setStyleSheet("color: #8a5a00;")
        outer.addWidget(notice)

    def _overview_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        grid = QGridLayout()
        self.overview_labels = {}
        for index, key in enumerate((
            "Total packages", "Verified signatures", "Unverified", "Corrupted/incomplete",
            "Duplicate packages", "Recent imports",
        )):
            value = QLabel("0")
            value.setStyleSheet("font-size: 16px; font-weight: 600;")
            self.overview_labels[key] = value
            grid.addWidget(QLabel(key), index, 0)
            grid.addWidget(value, index, 1)
        layout.addLayout(grid)

        by_manufacturer = QGroupBox("Manufacturers")
        box = QVBoxLayout(by_manufacturer)
        self.manufacturer_table = self._table(["Manufacturer", "Packages"])
        box.addWidget(self.manufacturer_table)
        layout.addWidget(by_manufacturer)

        recent = QGroupBox("Recently imported")
        recent_layout = QVBoxLayout(recent)
        self.recent_table = self._table(["Imported", "Model", "Manufacturer", "Format", "Archive"])
        recent_layout.addWidget(self.recent_table)
        layout.addWidget(recent)
        return widget

    def _repository_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        filters = QHBoxLayout()
        self.search_edit = QLineEdit()
        self.search_edit.setPlaceholderText("Search model, codename, chipset or build number")
        self.search_edit.returnPressed.connect(self._load_repository)
        filters.addWidget(self.search_edit)

        self.manufacturer_filter = QComboBox()
        self.manufacturer_filter.addItem("All")
        self.manufacturer_filter.addItems([
            "Samsung", "Tecno", "Infinix", "Xiaomi", "Redmi", "Oppo", "Vivo"
        ])
        self.android_filter = QComboBox()
        self.android_filter.addItem("All")
        self.region_filter = QComboBox()
        self.region_filter.addItem("All")
        self.format_filter = QComboBox()
        self.format_filter.addItem("All")
        self.format_filter.addItems([item.value for item in FirmwareFormat])
        for combo in (self.manufacturer_filter, self.android_filter, self.region_filter, self.format_filter):
            filters.addWidget(combo)

        search_button = QPushButton("Search")
        search_button.clicked.connect(self._load_repository)
        filters.addWidget(search_button)
        layout.addLayout(filters)

        self.repository_table = self._table([
            "ID", "Manufacturer", "Model", "Codename", "Chipset", "Android",
            "Build", "Region", "Format", "Size", "Archive", "SHA-256",
        ])
        self.repository_table.doubleClicked.connect(self._inspect_selected)
        layout.addWidget(self.repository_table)

        actions = QHBoxLayout()
        inspect_button = QPushButton("Inspect")
        inspect_button.clicked.connect(self._inspect_selected)
        compare_button = QPushButton("Compare with connected device")
        compare_button.clicked.connect(self._compare_selected)
        refresh_button = QPushButton("Refresh")
        refresh_button.clicked.connect(self.refresh_all)
        for button in (inspect_button, compare_button, refresh_button):
            actions.addWidget(button)
        layout.addLayout(actions)

        self.device_label = QLabel("No connected device report loaded.")
        self.device_label.setWordWrap(True)
        layout.addWidget(self.device_label)
        return widget

    def _inspector_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        self.inspector_text = QPlainTextEdit()
        self.inspector_text.setReadOnly(True)
        layout.addWidget(self.inspector_text)

        contents = QGroupBox("Package contents / detected partitions")
        content_layout = QVBoxLayout(contents)
        self.contents_table = self._table(["Entry"])
        content_layout.addWidget(self.contents_table)
        layout.addWidget(contents)
        return widget

    def _import_tab(self):
        widget = QWidget()
        layout = QVBoxLayout(widget)
        form = QFormLayout()
        self.file_edit = QLineEdit()
        self.file_edit.setReadOnly(True)
        browse = QPushButton("Select firmware file…")
        browse.clicked.connect(self._choose_file)
        file_row = QHBoxLayout()
        file_row.addWidget(self.file_edit)
        file_row.addWidget(browse)
        form.addRow("Firmware file", file_row)

        self.source_edit = QLineEdit()
        form.addRow("Source URL (optional)", self.source_edit)
        self.classification_combo = QComboBox()
        self.classification_combo.addItems([item.value for item in SourceClassification])
        form.addRow("Source classification", self.classification_combo)
        self.expected_hash_edit = QLineEdit()
        self.expected_hash_edit.setPlaceholderText("Optional trusted SHA-256 reference")
        form.addRow("Trusted SHA-256", self.expected_hash_edit)
        layout.addLayout(form)

        self.progress = QProgressBar()
        self.progress.setRange(0, 0)
        self.progress.setVisible(False)
        layout.addWidget(self.progress)

        import_button = QPushButton("Run guided import")
        import_button.clicked.connect(self._start_import)
        layout.addWidget(import_button)

        self.import_report = QPlainTextEdit()
        self.import_report.setReadOnly(True)
        layout.addWidget(self.import_report)
        return widget

    @staticmethod
    def _table(headers):
        table = QTableWidget(0, len(headers))
        table.setHorizontalHeaderLabels(headers)
        table.setSelectionBehavior(QAbstractItemView.SelectRows)
        table.setEditTriggers(QAbstractItemView.NoEditTriggers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        return table

    def refresh_all(self):
        self._load_overview()
        self._load_repository()

    def _load_overview(self):
        data = self.service.overview()
        values = {
            "Total packages": data["total"],
            "Verified signatures": data["verified"],
            "Unverified": data["unverified"],
            "Corrupted/incomplete": data["corrupted_or_incomplete"],
            "Duplicate packages": data["duplicate_packages"],
            "Recent imports": len(data["recent"]),
        }
        for key, value in values.items():
            self.overview_labels[key].setText(str(value))

        self._fill_table(
            self.manufacturer_table,
            [[name, count] for name, count in sorted(data["by_manufacturer"].items())],
        )
        self._fill_table(
            self.recent_table,
            [[
                item["imported_at"], item["exact_model"] or "-",
                item["manufacturer"] or "-", item["package_format"], item["archive_status"],
            ] for item in data["recent"]],
        )

    def _load_repository(self):
        filters = {
            "search": self.search_edit.text().strip() or None,
            "manufacturer": self.manufacturer_filter.currentText() if self.manufacturer_filter.currentIndex() else None,
            "android_version": self.android_filter.currentText() if self.android_filter.currentIndex() else None,
            "region": self.region_filter.currentText() if self.region_filter.currentIndex() else None,
            "package_format": self.format_filter.currentText() if self.format_filter.currentIndex() else None,
        }
        rows = self.service.search(**filters)
        android_values = sorted({row["android_version"] for row in rows if row["android_version"]})
        region_values = sorted({row["region"] for row in rows if row["region"]})
        for combo, values in ((self.android_filter, android_values), (self.region_filter, region_values)):
            current = combo.currentText()
            combo.blockSignals(True)
            combo.clear()
            combo.addItem("All")
            combo.addItems(values)
            index = combo.findText(current)
            combo.setCurrentIndex(max(index, 0))
            combo.blockSignals(False)

        self._fill_table(self.repository_table, [[
            row["id"], row["manufacturer"] or "-", row["exact_model"] or "-",
            row["codename"] or "-", row["chipset_model"] or "-", row["android_version"] or "-",
            row["build_number"] or "-", row["region"] or "-", row["package_format"],
            f"{row['file_size']:,}", row["archive_status"], row["sha256"] or "-",
        ] for row in rows])
        self._repository_rows = rows

    def _inspect_selected(self):
        row = self._selected_row(self.repository_table)
        if row is None:
            return
        package_id = int(self.repository_table.item(row, 0).text())
        data = self.service.inspect(package_id)
        if not data:
            return
        meta = data["metadata"]
        integrity = data["integrity"]
        verification = data["verification"]
        lines = [
            f"Record #{data['id']} — {data['filename']}",
            "",
            "METADATA",
            json.dumps(meta, indent=2, ensure_ascii=False),
            "",
            "INTEGRITY",
            json.dumps(integrity, indent=2, ensure_ascii=False),
            "",
            "SOURCE / VERIFICATION",
            f"Source URL: {data['source_url'] or '-'}",
            f"Source classification: {data['source_classification']}",
            f"Signature status: {verification['signature_status']}",
            f"Archive status: {verification['archive_status']}",
            verification["authenticity_claim"],
            "",
            "COMPATIBILITY",
            json.dumps(data["compatibility"], indent=2, ensure_ascii=False) if data["compatibility"] else "Not assessed.",
        ]
        self.inspector_text.setPlainText("\n".join(lines))
        entries = list(data["contents"]) + list(data["partitions"])
        self._fill_table(self.contents_table, [[entry] for entry in entries])
        self.tabs.setCurrentIndex(2)

    def _compare_selected(self):
        row = self._selected_row(self.repository_table)
        if row is None or self.device_report is None:
            return
        package_id = int(self.repository_table.item(row, 0).text())
        assessment = self.service.compare(self.device_report, package_id)
        if assessment:
            self._inspect_selected()

    def _choose_file(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Select firmware package", "",
            "Firmware packages (*.zip *.tar *.tar.md5 *.tgz *.gz *.img *.bin *.md5);;All files (*.*)",
        )
        if path:
            self.file_edit.setText(path)

    def _start_import(self):
        path = self.file_edit.text().strip()
        if not path:
            self.import_report.setPlainText("Select a firmware file first.")
            return
        classification = SourceClassification(self.classification_combo.currentText())
        self._thread = QThread(self)
        self._worker = ImportWorker(
            self.service, path, self.source_edit.text().strip(),
            classification, self.expected_hash_edit.text().strip(),
        )
        self._worker.moveToThread(self._thread)
        self._thread.started.connect(self._worker.run)
        self._worker.finished.connect(self._import_finished)
        self._worker.failed.connect(self._import_failed)
        self._worker.finished.connect(self._thread.quit)
        self._worker.failed.connect(self._thread.quit)
        self._thread.start()
        self.progress.setVisible(True)
        self.import_report.setPlainText("Importing…")

    def _import_finished(self, report):
        self.progress.setVisible(False)
        self.import_report.setPlainText(json.dumps(report.to_dict(), indent=2, ensure_ascii=False))
        self.refresh_all()

    def _import_failed(self, message):
        self.progress.setVisible(False)
        self.import_report.setPlainText("Import failed: " + message)

    def set_device_report(self, report):
        self.device_report = report
        if report:
            device = report.device
            self.device_label.setText(
                f"Connected device: {device.manufacturer or '?'} {device.model or '?'} "
                f"({device.serial}) — Android {device.android_release or '?'}"
            )
        else:
            self.device_label.setText("No connected device report loaded.")

    @staticmethod
    def _selected_row(table):
        selected = table.selectionModel().selectedRows()
        return selected[0].row() if selected else None

    @staticmethod
    def _fill_table(table, rows):
        table.setRowCount(0)
        for row_index, values in enumerate(rows):
            table.insertRow(row_index)
            for column, value in enumerate(values):
                table.setItem(row_index, column, QTableWidgetItem(str(value)))
