"""Desktop workspace tabs.

Each tab is a self-contained widget with its own workers and service handle.
"""

from app.ui.tabs.device_diagnostics import DeviceDiagnosticsTab
from app.ui.tabs.hardware_diagnostics import HardwareDiagnosticsTab
from app.ui.tabs.quality import QualityWorkspaceTab
from app.ui.tabs.security_admin import SecurityAdminTab
from app.ui.tabs.technician_workspace import TechnicianWorkspaceTab

__all__ = [
    "DeviceDiagnosticsTab",
    "HardwareDiagnosticsTab",
    "QualityWorkspaceTab",
    "SecurityAdminTab",
    "TechnicianWorkspaceTab",
]
