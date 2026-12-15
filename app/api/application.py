"""API application composition and HTTP server lifecycle."""

import os
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.api.handler import FirmwareAPIHandler
from app.identity_service.client import IdentityServiceClient
from app.services.connectivity.device_diagnostics import AndroidDeviceDiagnostics
from app.services.connectivity.mirror import DeviceMirrorService
from app.services.connectivity.remote import RemoteAccessService
from app.services.connectivity.service import ConnectivityWorkspaceService
from app.services.connectivity.wireless import WirelessSetupService
from app.services.dashboard import DashboardService
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.physical_pcb_verification import (
    PhysicalPCBVerificationService,
)
from app.services.firmware.workspace import FirmwareWorkspaceService
from app.services.intelligence import PenroseIntelligence
from app.services.maintenance import MaintenanceService
from app.services.pilot import (
    DeploymentPackageService,
    FeedbackIncorporationService,
    PilotValidationService,
    ReleaseReadinessService,
)
from app.services.quality import QualityWorkspaceService
from app.services.registration import RegistrationService
from app.services.remote_workstation.config import RemoteWorkstationConfig
from app.services.remote_workstation.qr import QRConnectService
from app.services.remote_workstation.session import RemoteWorkstationService
from app.services.repair import RepairWorkspaceService
from app.services.security import SecurityWorkspaceService


class FirmwareAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, workspace, diagnostics, repair, quality, security,
                 dashboard=None, connectivity=None, pilot=None, feedback=None,
                 release=None, packages=None, maintenance=None, remote=None,
                 registration=None, identity_client=None):
        self.workspace = workspace
        self.diagnostics = diagnostics
        self.repair = repair
        self.quality = quality
        self.security = security
        self.identity_client = identity_client
        self.registration = registration or RegistrationService(
            getattr(workspace, "db_path", None), audit=security.audit
        )
        self.connectivity = connectivity or ConnectivityWorkspaceService(
            getattr(workspace, "db_path", None),
            audit=security.audit,
            rbac=security.rbac,
        )
        self.device_diagnostics = AndroidDeviceDiagnostics(self.connectivity)
        self.pcb_verification = PhysicalPCBVerificationService(getattr(workspace, "db_path", None))
        self.intelligence = PenroseIntelligence()
        self.mirror = DeviceMirrorService(self.connectivity)
        self.wireless = WirelessSetupService(self.connectivity)
        self.remote_access = RemoteAccessService(self.connectivity)
        gateway = getattr(self.diagnostics, "gateway", None)
        register_paths = getattr(self.connectivity, "register_tool_path_target", None)
        if gateway is not None and callable(register_paths):
            register_paths(gateway)
        self.dashboard = dashboard or DashboardService(
            db_path=getattr(workspace, "db_path", None),
            diagnostics=diagnostics,
            security=security,
            connectivity=self.connectivity,
        )
        db_path = getattr(workspace, "db_path", None)
        self.pilot = pilot or PilotValidationService(
            db_path, audit=security.audit, rbac=security.rbac
        )
        self.feedback = feedback or FeedbackIncorporationService(
            db_path, audit=security.audit, rbac=security.rbac, validation=self.pilot
        )
        self.release = release or ReleaseReadinessService(
            db_path, security=security, validation=self.pilot, feedback=self.feedback,
            audit=security.audit, rbac=security.rbac,
        )
        self.packages = packages or DeploymentPackageService(
            db_path, readiness=self.release, validation=self.pilot, feedback=self.feedback,
            audit=security.audit, rbac=security.rbac,
        )
        self.maintenance = maintenance or MaintenanceService(
            db_path, audit=security.audit, rbac=security.rbac
        )
        self.remote = remote or RemoteWorkstationService(
            db_path,
            config=RemoteWorkstationConfig.load(
                root=Path(__file__).resolve().parents[2]
            ),
            audit=security.audit,
            rbac=security.rbac,
            diagnostics=self.diagnostics,
        )
        self.remote_qr = QRConnectService(
            remote_service=self.remote,
            connectivity_service=self.connectivity,
        )
        super().__init__(address, FirmwareAPIHandler)

    def close(self):
        """Stop the in-process scheduler before releasing the listener."""
        try:
            self.remote.close_all()
        finally:
            try:
                self.maintenance.stop_scheduler()
            finally:
                super().server_close()


def build_server(host="127.0.0.1", port=8765, db_path=None, diagnostics=None,
                 repair=None, quality=None, security=None, dashboard=None,
                 connectivity=None, pilot=None, feedback=None, release=None,
                 packages=None, maintenance=None, remote=None, registration=None, identity_client=None, remote_qr=None):
    workspace = FirmwareWorkspaceService(db_path)
    diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
    repair = repair or RepairWorkspaceService(
        db_path, diagnostics=diagnostics, firmware=workspace
    )
    quality = quality or QualityWorkspaceService(
        db_path, diagnostics=diagnostics, repair=repair
    )
    security = security or SecurityWorkspaceService(db_path)
    if identity_client is None and os.environ.get("PENROSE_IDENTITY_SERVICE_URL"):
        identity_client = IdentityServiceClient(
            os.environ["PENROSE_IDENTITY_SERVICE_URL"],
            os.environ.get("PENROSE_IDENTITY_SERVICE_TOKEN", ""),
        )
    connectivity = connectivity or ConnectivityWorkspaceService(
        db_path, audit=security.audit, rbac=security.rbac
    )
    dashboard = dashboard or DashboardService(
        db_path=db_path, diagnostics=diagnostics, security=security,
        connectivity=connectivity,
    )
    server = FirmwareAPIServer(
        (host, port), workspace, diagnostics, repair, quality, security, dashboard,
        connectivity, pilot, feedback, release, packages, maintenance, remote,
        registration, identity_client,
    )
    if remote_qr is not None:
        server.remote_qr = remote_qr
    return server


