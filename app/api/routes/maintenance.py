"""Maintenance job routes."""

from app.api.errors import APIError


class MaintenanceRoutes:
    """Composable route group; the handler supplies shared helpers."""

    def _get_maintenance(self, path, query):
        if path.startswith("/api/maintenance"):
            if path == "/api/maintenance":
                identity = self._identity(
                    query=query, permission="maintenance.view", legacy_enforce=True
                )
                return 200, {
                    "capabilities": self.maintenance.capabilities(),
                    "jobs": self.maintenance.list_jobs(identity),
                    "history": self.maintenance.list_history(limit=100, identity=identity),
                }
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/history"):
                identity = self._identity(
                    query=query, permission="maintenance.view", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, {"history": self.maintenance.list_history(job_id=job_id, identity=identity)}
            raise APIError(404, f"unknown maintenance endpoint: {path}")

    def _post_maintenance(self, path, body):
        if path.startswith("/api/maintenance"):
            if path == "/api/maintenance/jobs":
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                return 201, self.maintenance.create_job(
                    name=body.get("name"), scope=body.get("scope"),
                    retention_days=body.get("retention_days", 30),
                    interval_hours=body.get("interval_hours", 24),
                    enabled=body.get("enabled", False),
                    dry_run_default=body.get("dry_run_default", True),
                    identity=identity,
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/enable"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.set_enabled(
                    job_id, enabled=True, identity=identity
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/disable"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.set_enabled(
                    job_id, enabled=False, identity=identity
                )
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/preview"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                return 200, self.maintenance.preview(job_id, identity=identity)
            if path.startswith("/api/maintenance/jobs/") and path.endswith("/run"):
                identity = self._identity(
                    body=body, permission="maintenance.run", legacy_enforce=True
                )
                job_id = self._as_int(path.split("/")[4], "job_id")
                dry_run = body.get("dry_run")
                return 200, self.maintenance.run_now(
                    job_id, dry_run=dry_run, identity=identity
                )
            raise APIError(404, f"unknown maintenance endpoint: {path}")
