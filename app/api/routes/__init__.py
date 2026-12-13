"""Composable HTTP route mixins for :mod:`app.api.server`.

Each module owns one bounded HTTP surface. The handler composes them; the
service layer stays independent of HTTP.
"""

from app.api.routes.admin import AdminRoutes
from app.api.routes.connectivity import ConnectivityRoutes
from app.api.routes.core import CoreRoutes
from app.api.routes.diagnostics import DiagnosticsRoutes
from app.api.routes.device_tracking import DeviceTrackingRoutes
from app.api.routes.hardware import HardwareRoutes
from app.api.routes.intelligence import IntelligenceRoutes
from app.api.routes.maintenance import MaintenanceRoutes
from app.api.routes.pages import PageRoutes
from app.api.routes.pilot import PilotRoutes
from app.api.routes.quality import QualityRoutes
from app.api.routes.registration import RegistrationRoutes
from app.api.routes.remote_workstation import RemoteWorkstationRoutes
from app.api.routes.repair import RepairRoutes

__all__ = [
    "AdminRoutes",
    "ConnectivityRoutes",
    "CoreRoutes",
    "DiagnosticsRoutes",
    "DeviceTrackingRoutes",
    "HardwareRoutes",
    "IntelligenceRoutes",
    "MaintenanceRoutes",
    "PageRoutes",
    "PilotRoutes",
    "QualityRoutes",
    "RegistrationRoutes",
    "RemoteWorkstationRoutes",
    "RepairRoutes",
]
