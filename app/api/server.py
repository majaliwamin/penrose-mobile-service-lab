"""Command-line entry point for the Penrose local API."""

import argparse
import os
import sys

from app import __version__
from app.api.application import FirmwareAPIServer, build_server
from app.core.config import (
    DEPLOYMENT_MODE_ENV,
    QR_DEV_ACCESS_ENV,
    qr_dev_access_enabled,
    qr_dev_access_requested,
)
from app.core.logging import get_logger
from app.services.security import SecurityWorkspaceService

__all__ = ["FirmwareAPIServer", "__version__", "build_server", "main"]

_log = get_logger("api")


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--host", default=os.environ.get("PENROSE_API_HOST", "127.0.0.1"))
    parser.add_argument("--port", type=int, default=int(os.environ.get("PENROSE_API_PORT", "8765")))
    parser.add_argument("--db-path", default=None, help="Optional SQLite database path")
    args = parser.parse_args(argv)

    if qr_dev_access_enabled():
        print(
            "WARNING: development QR access is enabled "
            f"({DEPLOYMENT_MODE_ENV}=development, {QR_DEV_ACCESS_ENV}=1). "
            "Unauthenticated local requests are limited to a development "
            "technician identity for the remote-workstation QR and "
            "hardware-intelligence workflows; administrative and unrelated "
            "APIs keep normal authentication. Do not expose this server "
            "beyond a trusted development machine/LAN.",
            file=sys.stderr,
        )
    elif qr_dev_access_requested():
        print(
            f"Notice: {QR_DEV_ACCESS_ENV} is ignored because "
            f"{DEPLOYMENT_MODE_ENV} is not 'development' (fail-closed).",
            file=sys.stderr,
        )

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
