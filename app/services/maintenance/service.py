"""Admin-configured, RBAC-gated local maintenance and retention jobs.

Execution model: the scheduler is in-process and runs only while the app is
running. It does not register with Windows Task Scheduler and does not run when
the application is closed. Retention is file-only and limited to an explicit
allowlist of local artifact/log directories; no live database record is deleted.
"""

import threading
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import ClassVar

from app.core.config import data_dir
from app.core.database import get_session, session_scope
from app.models.maintenance import MaintenanceJob, MaintenanceRun
from app.services.security.admin_audit_service import AdminAuditService
from app.services.security.rbac_service import RBACService

from ..pilot.common import (
    canonical_json,
    identity_context,
    redact,
    require_choice,
    require_text,
)

ALLOWED_SCOPES = ("release_packages", "logs", "support_bundles")
JOB_TYPES = ("retention",)
MAX_PREVIEW_ROWS = 200


class MaintenanceError(ValueError):
    """Raised for invalid or unsafe maintenance configuration."""


class MaintenanceService:
    """Safe local job registry, runner, history store and in-process scheduler."""

    ACTION_PERMISSIONS: ClassVar[dict[str, str]] = {
        "view": "maintenance.view",
        "configure": "maintenance.run",
        "run": "maintenance.run",
    }

    def __init__(self, db_path=None, *, audit=None, rbac=None, root=None):
        self.db_path = db_path
        self.audit = audit or AdminAuditService(db_path)
        self.rbac = rbac or RBACService(db_path)
        self.root = Path(root or data_dir()).expanduser().resolve()
        self._locks: dict[int, threading.Lock] = {}
        self._guard = threading.Lock()
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None

    # --------------------------------------------------------------- internal
    def _require(self, identity, action):
        permission = self.ACTION_PERMISSIONS[action]
        actor, role = identity_context(identity)
        try:
            self.rbac.require(role, permission)
        except PermissionError:
            self.audit.record_lifecycle(
                "release.blocked", actor=actor, role=role,
                target_type="maintenance", target_id="", outcome="permission_denied",
                permission=permission,
            )
            raise
        return actor, role

    def _audit(self, action, *, actor, role, job_id, outcome, **details):
        return self.audit.record_lifecycle(
            action, actor=actor, role=role, target_type="maintenance_job",
            target_id=str(job_id), outcome=outcome,
            evidence_ref=f"maintenance_job:{job_id}", **details,
        )

    @staticmethod
    def _job(session, job_id):
        row = session.get(MaintenanceJob, job_id)
        if row is None:
            raise MaintenanceError(f"maintenance job {job_id} was not found")
        return row

    def _lock_for(self, job_id):
        with self._guard:
            return self._locks.setdefault(int(job_id), threading.Lock())

    @staticmethod
    def _aware(value):
        if value is None:
            return None
        return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)

    # ------------------------------------------------------------ capabilities
    def capabilities(self):
        return {
            "execution_model": (
                "In-process scheduler only; jobs run while this application is running. "
                "Windows Task Scheduler/service integration is not implemented."
            ),
            "job_types": list(JOB_TYPES),
            "retention_scopes": list(ALLOWED_SCOPES),
            "scope_root": str(self.root),
            "max_preview_rows": MAX_PREVIEW_ROWS,
            "retention_policy": (
                "Files only, older than the configured retention_days, inside an allowlisted "
                "directory under the local data directory. Live database records are never deleted."
            ),
            "permissions": {
                "view": "maintenance.view", "configure": "maintenance.run", "run": "maintenance.run",
            },
            "scheduler": self.scheduler_status(),
        }

    def scheduler_status(self):
        with get_session(self.db_path) as session:
            enabled = session.query(MaintenanceJob).filter(MaintenanceJob.enabled.is_(True)).count()
        return {
            "running": bool(self._thread and self._thread.is_alive()),
            "enabled_jobs": int(enabled),
            "execution_model": "in-process only; stops when this application process exits",
        }

    # ------------------------------------------------------------------- jobs
    def create_job(self, *, name, scope, retention_days=30, interval_hours=24,
                   enabled=False, dry_run_default=True, identity=None):
        actor, role = self._require(identity, "configure")
        name = require_text(name, "name", 120)
        scope = require_choice(scope, ALLOWED_SCOPES, "scope")
        retention_days = int(retention_days)
        interval_hours = int(interval_hours)
        if not 1 <= retention_days <= 3650:
            raise MaintenanceError("retention_days must be between 1 and 3650")
        if not 1 <= interval_hours <= 720:
            raise MaintenanceError("interval_hours must be between 1 and 720")
        now = datetime.now(UTC)
        with session_scope(self.db_path) as session:
            if session.query(MaintenanceJob).filter_by(name=name).first():
                raise MaintenanceError(f"maintenance job {name} already exists")
            row = MaintenanceJob(
                name=name, job_type="retention", scope=scope,
                retention_days=retention_days, interval_hours=interval_hours,
                enabled=bool(enabled), dry_run_default=bool(dry_run_default),
                created_by=actor, created_at=now, updated_at=now,
                next_run_at=now + timedelta(hours=interval_hours),
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._audit(
            "maintenance.job_created", actor=actor, role=role, job_id=result["id"],
            outcome="created", name=name, scope=scope,
            retention_days=retention_days, interval_hours=interval_hours,
            enabled=bool(enabled), dry_run_default=bool(dry_run_default),
        )
        return result

    def list_jobs(self, identity=None):
        self._require(identity, "view")
        with get_session(self.db_path) as session:
            return [row.to_dict() for row in session.query(MaintenanceJob).order_by(MaintenanceJob.id).all()]

    def set_enabled(self, job_id, *, enabled, identity=None):
        actor, role = self._require(identity, "configure")
        with session_scope(self.db_path) as session:
            row = self._job(session, job_id)
            row.enabled = bool(enabled)
            row.updated_at = datetime.now(UTC)
            if enabled and row.next_run_at is None:
                row.next_run_at = datetime.now(UTC) + timedelta(hours=row.interval_hours)
            result = row.to_dict()
        action = "maintenance.job_enabled" if enabled else "maintenance.job_disabled"
        self._audit(action, actor=actor, role=role, job_id=job_id, outcome="enabled" if enabled else "disabled")
        return result

    def list_history(self, *, job_id=None, limit=100, identity=None):
        self._require(identity, "view")
        limit = max(1, min(int(limit), 500))
        with get_session(self.db_path) as session:
            query = session.query(MaintenanceRun)
            if job_id:
                query = query.filter(MaintenanceRun.job_id == int(job_id))
            return [row.to_dict() for row in query.order_by(MaintenanceRun.id.desc()).limit(limit).all()]

    # ------------------------------------------------------------------ runner
    def _candidates(self, job, *, now):
        scope_root = (self.root / job.scope).resolve()
        try:
            scope_root.relative_to(self.root)
        except ValueError as exc:
            raise MaintenanceError("retention scope escapes the local data directory") from exc
        if not scope_root.exists():
            return [], 0
        cutoff = now - timedelta(days=int(job.retention_days))
        preview = []
        overflow = 0
        paths = sorted(scope_root.rglob("*"), key=lambda item: str(item).lower())
        for path in paths:
            if path.is_symlink() or not path.is_file() or path.name == "manifest.json":
                continue
            try:
                stat = path.stat()
                modified = datetime.fromtimestamp(stat.st_mtime, tz=UTC)
            except OSError:
                continue
            if modified >= cutoff:
                continue
            try:
                relative = path.resolve().relative_to(self.root).as_posix()
            except (OSError, ValueError):
                continue
            if len(preview) < MAX_PREVIEW_ROWS:
                preview.append({
                    "path": relative,
                    "age_days": max(0, (now - modified).days),
                    "size_bytes": int(stat.st_size),
                })
            else:
                overflow += 1
        return preview, overflow

    def _record_run(self, *, job_id, actor, role, mode, status, started, scanned, deleted,
                    skipped, preview, details, error=""):
        with session_scope(self.db_path) as session:
            row = MaintenanceRun(
                job_id=int(job_id), actor=redact(actor, 120), role=redact(role, 40),
                mode=mode, status=status, scanned=int(scanned), deleted=int(deleted),
                skipped=int(skipped), preview_json=canonical_json(preview[:MAX_PREVIEW_ROWS]),
                details_json=canonical_json(details), error_redacted=redact(error, 1000),
                started_at=started, finished_at=datetime.now(UTC),
            )
            session.add(row)
            session.flush()
            return row.to_dict()

    def run_now(self, job_id, *, dry_run=None, identity=None):
        actor, role = self._require(identity, "run")
        return self._execute(job_id, actor=actor, role=role, dry_run=dry_run,
                             triggered_by="api")

    def preview(self, job_id, *, identity=None):
        return self.run_now(job_id, dry_run=True, identity=identity)

    def _execute(self, job_id, *, actor, role, dry_run=None, triggered_by="manual"):
        lock = self._lock_for(job_id)
        if not lock.acquire(blocking=False):
            started = datetime.now(UTC)
            self._record_run(
                job_id=job_id, actor=actor, role=role, mode="preview", status="skipped",
                started=started, scanned=0, deleted=0, skipped=0, preview=[],
                details={"reason": "another_run_active"},
            )
            self._audit(
                "maintenance.run_skipped", actor=actor, role=role, job_id=job_id,
                outcome="skipped", reason="another_run_active", triggered_by=triggered_by,
            )
            return {"status": "skipped", "reason": "another_run_active", "job_id": job_id}
        try:
            with get_session(self.db_path) as session:
                job = self._job(session, job_id)
                snapshot = job.to_dict()
            mode = "dry_run" if (dry_run if dry_run is not None else snapshot["dry_run_default"]) else "apply"
            started = datetime.now(UTC)
            self._audit(
                "maintenance.run_started", actor=actor, role=role, job_id=job_id,
                outcome=mode, mode=mode, scope=snapshot["scope"], triggered_by=triggered_by,
            )
            try:
                with get_session(self.db_path) as session:
                    row = self._job(session, job_id)
                    preview, overflow = self._candidates(row, now=started)
                deleted = 0
                failures = []
                if mode == "apply":
                    for item in preview:
                        target = self.root / item["path"]
                        try:
                            if target.is_file() and not target.is_symlink():
                                target.unlink()
                                deleted += 1
                        except OSError as exc:
                            failures.append(f"{item['path']}: {type(exc).__name__}")
                status = "failed" if failures else "success"
                error = "; ".join(failures)
                details = {
                    "scope": snapshot["scope"], "retention_days": snapshot["retention_days"],
                    "overflow": overflow, "triggered_by": triggered_by,
                }
                record = self._record_run(
                    job_id=job_id, actor=actor, role=role, mode=mode, status=status,
                    started=started, scanned=len(preview) + overflow, deleted=deleted,
                    skipped=overflow, preview=preview, details=details, error=error,
                )
                with session_scope(self.db_path) as session:
                    job_row = self._job(session, job_id)
                    job_row.last_run_at = started
                    job_row.updated_at = datetime.now(UTC)
                    job_row.next_run_at = datetime.now(UTC) + timedelta(hours=job_row.interval_hours)
                audit_action = "maintenance.run_completed" if status == "success" else "maintenance.run_failed"
                self._audit(
                    audit_action, actor=actor, role=role, job_id=job_id, outcome=status,
                    mode=mode, scanned=record["scanned"], deleted=deleted, skipped=overflow,
                    error=error,
                )
                return {
                    "job_id": job_id, "status": status, "mode": mode,
                    "scanned": record["scanned"], "deleted": deleted, "skipped": overflow,
                    "preview": preview, "error": error,
                }
            except Exception as exc:  # noqa: BLE001 - failures must be audited and redacted
                error = f"{type(exc).__name__}: {redact(str(exc), 300)}"
                self._record_run(
                    job_id=job_id, actor=actor, role=role, mode="preview", status="failed",
                    started=started, scanned=0, deleted=0, skipped=0, preview=[],
                    details={"triggered_by": triggered_by}, error=error,
                )
                self._audit(
                    "maintenance.run_failed", actor=actor, role=role, job_id=job_id,
                    outcome="failed", error=error, triggered_by=triggered_by,
                )
                return {"job_id": job_id, "status": "failed", "error": error}
        except Exception as exc:  # noqa: BLE001 - pre-run failures must not escape unaudited
            error = f"{type(exc).__name__}: {redact(str(exc), 300)}"
            self._audit(
                "maintenance.run_failed", actor=actor, role=role, job_id=job_id,
                outcome="failed", error=error, triggered_by=triggered_by,
            )
            return {"job_id": job_id, "status": "failed", "error": error}
        finally:
            lock.release()

    # -------------------------------------------------------------- scheduler
    def run_due(self, *, now=None):
        """Run enabled jobs whose next_run_at is due. Returns attempted job ids."""
        current = self._aware(now) or datetime.now(UTC)
        with get_session(self.db_path) as session:
            due = [
                row.to_dict() for row in session.query(MaintenanceJob)
                .filter(MaintenanceJob.enabled.is_(True)).all()
                if self._aware(row.next_run_at) is not None
                and self._aware(row.next_run_at) <= current
            ]
        attempted = []
        for job in due:
            attempted.append(job["id"])
            self._execute(
                job["id"], actor="scheduler", role="system", dry_run=job["dry_run_default"],
                triggered_by="scheduler",
            )
        return attempted

    def start_scheduler(self):
        if self._thread and self._thread.is_alive():
            return False
        self._stop.clear()
        self._thread = threading.Thread(target=self._scheduler_loop, name="penrose-maintenance", daemon=True)
        self._thread.start()
        return True

    def stop_scheduler(self, *, timeout=2.0):
        self._stop.set()
        if self._thread and self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(timeout=timeout)
        return not bool(self._thread and self._thread.is_alive())

    def _scheduler_loop(self):
        while not self._stop.wait(1.0):
            try:
                self.run_due()
            except Exception as exc:  # noqa: BLE001 - keep the local scheduler alive
                error = f"{type(exc).__name__}: {redact(str(exc), 300)}"
                self.audit.record_lifecycle(
                    "maintenance.run_failed", actor="scheduler", role="system",
                    target_type="maintenance_scheduler", target_id="tick",
                    outcome="failed", evidence_ref="maintenance://scheduler", error=error,
                )


__all__ = ["ALLOWED_SCOPES", "JOB_TYPES", "MaintenanceError", "MaintenanceService"]
