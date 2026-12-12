"""Main application window combining diagnostics, firmware and repair workflows."""

from PySide6.QtWidgets import QMainWindow, QTabWidget

from app.ui.firmware_workspace import FirmwareWorkspace
from app.ui.tabs.device_diagnostics import DeviceDiagnosticsTab
from app.ui.tabs.hardware_diagnostics import HardwareDiagnosticsTab
from app.ui.tabs.quality import QualityWorkspaceTab
from app.ui.tabs.security_admin import SecurityAdminTab
from app.ui.tabs.technician_workspace import TechnicianWorkspaceTab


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
