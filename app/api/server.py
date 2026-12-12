"""Local JSON API exposing firmware, diagnostic, repair, quality and admin workspaces.

The server binds to loopback by default. Diagnostics, firmware analysis,
Phase 10 QA/compliance analytics and Phase 11 administration are read-only with
respect to devices. Repair execution is disabled unless explicitly opted in at
process start and is limited to named, preflight-gated, confirmation-bound
operations. Phase 11 adds local authentication, RBAC and explicit audited
backup/restore. No bootloader, FRP, MDM, ownership bypass or IMEI tracking is
supported.
"""

import argparse
import os
import sys
from http.server import ThreadingHTTPServer
from pathlib import Path

from app.api.handler import FirmwareAPIHandler
from app.core.logging import get_logger
from app.services.connectivity.device_diagnostics import AndroidDeviceDiagnostics
from app.services.connectivity.mirror import DeviceMirrorService
from app.services.connectivity.remote import RemoteAccessService
from app.services.connectivity.service import ConnectivityWorkspaceService
from app.services.connectivity.wireless import WirelessSetupService
from app.services.dashboard import DashboardService
from app.services.diagnostics import DiagnosticsWorkspaceService
from app.services.diagnostics.physical_pcb_verification import (\n    PhysicalPCBVerificationService,\n)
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
from app.services.remote_workstation.session import RemoteWorkstationService
from app.services.repair import RepairWorkspaceService
from app.services.security import SecurityWorkspaceService

_log = get_logger("api")


class FirmwareAPIServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, workspace, diagnostics, repair, quality, security,
                 dashboard=None, connectivity=None, pilot=None, feedback=None,
                 release=None, packages=None, maintenance=None, remote=None,
                 registration=None):
        self.workspace = workspace
        self.diagnostics = diagnostics
        self.repair = repair
        self.quality = quality
        self.security = security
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
                 packages=None, maintenance=None, remote=None, registration=None):
    workspace = FirmwareWorkspaceService(db_path)
    diagnostics = diagnostics or DiagnosticsWorkspaceService(db_path)
    repair = repair or RepairWorkspaceService(
        db_path, diagnostics=diagnostics, firmware=workspace
    )
    quality = quality or QualityWorkspaceService(
        db_path, diagnostics=diagnostics, repair=repair
    )
    security = security or SecurityWorkspaceService(db_path)
    connectivity = connectivity or ConnectivityWorkspaceService(
        db_path, audit=security.audit, rbac=security.rbac
    )
    dashboard = dashboard or DashboardService(
        db_path=db_path, diagnostics=diagnostics, security=security,
        connectivity=connectivity,
    )
    return FirmwareAPIServer(
        (host, port), workspace, diagnostics, repair, quality, security, dashboard,
        connectivity, pilot, feedback, release, packages, maintenance, remote,
        registration,
    )


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("PENROSE_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PENROSE_API_PORT", "8765")))
    parser.add_argument("--db-path", default=None, help="Optional SQLite database path")
    args = parser.parse_args(argv)

    # Phase 11 startup preflight: fail closed on blocking checks (for example a
    # read-only data directory) and surface actionable detail before binding.
    security = SecurityWorkspaceService(args.db_path)
    health = security.health()
    if health["status"] == "blocked":
        blocking = ", ".join(health.get("blocking_checks", [])) or "unknown"
        _log.error("startup preflight blocked by: %s", blocking)
        print(f"Startup preflight blocked by: {blocking}", file=sys.stderr)
        for check in health.get("checks", []):
            if check.get("status") == "fail":
                print(f"  {check['name']}: {check.get('detail', '')}", file=sys.stderr)
        print("Fix the checks above and restart the server.", file=sys.stderr)
        return 2
    for check in health.get("checks", []):
        if check.get("status") in {"warn", "info"}:
            _log.info("preflight %s: %s", check.get("name"), check.get("detail"))

    server = build_server(args.host, args.port, args.db_path, security=security)
    started = server.maintenance.start_scheduler()
    host, port = server.server_address[:2]
    _log.info("API listening on http://%s:%s", host, port)
    print(f"Penrose firmware API listening on http://{host}:{port}")
    print(
        "Maintenance scheduler: "
        + ("in-process and active while this API process runs" if started
           else "already active in this process")
    )
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
