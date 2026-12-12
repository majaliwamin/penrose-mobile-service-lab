"""Windows/local deployment preflight and support readiness checks."""

import importlib.util
import os
import platform
import shutil
import sqlite3
import sys
import tempfile
from datetime import UTC, datetime
from pathlib import Path

from app import __version__
from app.core.config import db_path as default_db_path

_REQUIRED_DIRS = ("logs", "backups", "support_bundles")
EXPECTED_ALEMBIC_HEAD = "010_verified_identity_emails"


def _migration_version(path):
    connection = None
    try:
        connection = sqlite3.connect(path)
        row = connection.execute(
            "SELECT version_num FROM alembic_version LIMIT 1"
        ).fetchone()
        return row[0] if row else "unversioned"
    except sqlite3.Error:
        return "unavailable"
    finally:
        if connection is not None:
            connection.close()


class DeploymentReadinessService:
    """Report actionable, non-destructive deployment checks."""

    def __init__(self, db_path=None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.data_dir = self.db_path.parent

    def check(self):
        checks = []
        target = self.db_path

        checks.append({
            "name": "python",
            "status": "pass" if sys.version_info >= (3, 12) else "fail",
            "detail": platform.python_version(),
        })
        for module in ("sqlalchemy", "alembic"):
            checks.append({
                "name": module,
                "status": "pass" if importlib.util.find_spec(module) else "fail",
                "detail": "installed" if importlib.util.find_spec(module) else "missing",
            })
        ui_available = importlib.util.find_spec("PySide6") is not None
        checks.append({
            "name": "PySide6",
            "status": "pass" if ui_available else "info",
            "detail": "desktop UI available" if ui_available else "optional desktop UI unavailable; web UI still available",
        })

        try:
            with tempfile.NamedTemporaryFile(
                prefix="penrose-write-", dir=self.data_dir, delete=True
            ):
                pass
            writable = True
        except OSError:
            writable = False
        checks.append({
            "name": "data_dir_writable",
            "status": "pass" if writable else "fail",
            "detail": str(self.data_dir),
        })

        for name in _REQUIRED_DIRS:
            directory = self.data_dir / name
            try:
                directory.mkdir(parents=True, exist_ok=True)
                status = "pass"
            except OSError:
                status = "fail"
            checks.append({
                "name": f"directory:{name}",
                "status": status,
                "detail": str(directory),
            })

        db_exists = target.exists()
        checks.append({
            "name": "database",
            "status": "pass" if db_exists else "warn",
            "detail": str(target) if db_exists else "database will be created on first run",
        })
        checks.append({
            "name": "alembic_head",
            "status": "pass" if _migration_version(target) == EXPECTED_ALEMBIC_HEAD else "warn",
            "detail": _migration_version(target),
        })
        checks.append({
            "name": "platform",
            "status": "info",
            "detail": f"{platform.system()} {platform.release()}",
        })
        for executable in ("adb", "fastboot"):
            found = shutil.which(executable) or shutil.which(executable + ".exe")
            checks.append({
                "name": f"tool:{executable}",
                "status": "pass" if found else "info",
                "detail": found or "not on PATH; diagnostics report unavailable states",
            })
        checks.append({
            "name": "repair_modifying_opt_in",
            "status": "pass" if not os.environ.get("PENROSE_REPAIR_ALLOW_MODIFYING") else "warn",
            "detail": (
                "disabled (read-only repair analysis)"
                if not os.environ.get("PENROSE_REPAIR_ALLOW_MODIFYING")
                else "enabled for this process only; explicit confirmations still required"
            ),
        })

        failed = [item["name"] for item in checks if item["status"] == "fail"]
        return {
            "status": "blocked" if failed else "ready",
            "app_version": __version__,
            "checked_at": datetime.now(UTC).isoformat(),
            "platform": platform.system(),
            "data_dir": str(self.data_dir),
            "checks": checks,
            "blocking_checks": failed,
        }


__all__ = ["DeploymentReadinessService"]
