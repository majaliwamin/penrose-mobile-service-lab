"""Explicit, permission-gated, integrity-checked backup and restore.

Backup uses SQLite's online backup API and stores a manifest with SHA-256
hashes. Restore validates the manifest before any live file is touched, creates
a pre-restore safety backup, disposes cached engines for Windows-safe file
replacement, and records every attempt in the Phase 11 append-only audit chain.
"""

import hashlib
import json
import os
import shutil
import sqlite3
import uuid
from datetime import UTC, datetime
from pathlib import Path

from app import __version__
from app.core.config import data_dir as default_data_dir
from app.core.config import db_path as default_db_path
from app.core.database import dispose_engines, init_db, session_scope
from app.services.diagnostics.redaction import snippet

from .rbac_service import normalise_role

INCLUDED_DIRS = (
    "diagnostic_reports",
    "repair_reports",
    "quality_reports",
    "compliance_exports",
    "support_bundles",
)
EXCLUDED = (
    "firmware binary repository",
    "raw logs",
    "plaintext credentials and secret values",
    "device partitions",
)


def _dumps(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, default=str)


def _now():
    return datetime.now(UTC)


def _sha256_file(path):
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _stamp():
    return _now().strftime("%Y%m%dT%H%M%S%fZ")


def _safe_relative(relative):
    path = Path(str(relative))
    if path.is_absolute() or ".." in path.parts:
        raise ValueError("manifest contains an unsafe path")
    return path


class BackupRestoreService:
    """Create, validate and explicitly restore local backup packages."""

    def __init__(self, db_path=None, audit=None, rbac=None, settings=None):
        self.db_path = Path(db_path) if db_path else default_db_path()
        self.data_dir = self.db_path.parent or default_data_dir()
        self.backup_dir = self.data_dir / "backups"
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.audit = audit
        self.rbac = rbac
        self.settings = settings

    def _require(self, actor_role, permission):
        if self.rbac is None:
            from .rbac_service import RBACService

            self.rbac = RBACService(self.db_path)
        self.rbac.require(actor_role, permission)
        return normalise_role(actor_role)

    def _record(self, action, **kwargs):
        if self.audit is not None:
            self.audit.record(action, **kwargs)

    def _db_version(self, database_path):
        connection = None
        try:
            connection = sqlite3.connect(database_path)
            row = connection.execute(
                "SELECT version_num FROM alembic_version LIMIT 1"
            ).fetchone()
            return row[0] if row else "unversioned"
        except sqlite3.Error:
            return "unavailable"
        finally:
            if connection is not None:
                connection.close()

    def capabilities(self):
        include_reports = True
        if self.settings is not None:
            include_reports = self.settings.get_bool("backup.include_reports", True)
        return {
            "status": "available",
            "database": str(self.db_path),
            "package_root": str(self.backup_dir),
            "included": ["sqlite_database", "config_metadata", "phase11_manifest"]
            + (list(INCLUDED_DIRS) if include_reports else []),
            "excluded": list(EXCLUDED),
            "restore_requirements": [
                "backup.restore permission",
                "explicit confirm=true",
                "manifest and checksum validation",
                "pre-restore safety backup",
            ],
            "device_modification": "disabled",
        }

    def list_backups(self):
        from app.models.security import BackupRecord

        with session_scope(self.db_path) as session:
            rows = session.query(BackupRecord).order_by(BackupRecord.id).all()
            return [row.to_dict() for row in rows]

    def create_backup(self, *, actor="local-user", actor_role="administrator",
                      label="", internal=False):
        """Create a timestamped backup package; never modifies device state."""
        if internal:
            role = normalise_role(actor_role)
        else:
            role = self._require(actor_role, "backup.create")
        label_redacted = snippet(label or "scheduled backup", 160) or "scheduled backup"
        database_path = self.db_path
        init_db(database_path)
        staging = self.backup_dir / f".staging-{_stamp()}-{uuid.uuid4().hex[:8]}"
        final = self.backup_dir / f"backup-{_stamp()}-{uuid.uuid4().hex[:6]}"
        try:
            free_bytes = shutil.disk_usage(self.backup_dir).free
            required_bytes = (32 * 1024 * 1024) + (database_path.stat().st_size * 2)
            if free_bytes < required_bytes:
                raise OSError(
                    "insufficient disk space for backup: "
                    f"{free_bytes} bytes free, {required_bytes} bytes required"
                )
            staging.mkdir(parents=True, exist_ok=False)
            staged_db = staging / "database.sqlite3"
            source = sqlite3.connect(database_path)
            try:
                try:
                    source.execute("PRAGMA wal_checkpoint(TRUNCATE)")
                except sqlite3.Error:
                    pass
                destination = sqlite3.connect(staged_db)
                try:
                    source.backup(destination)
                finally:
                    destination.close()
            finally:
                source.close()

            include_reports = True
            if self.settings is not None:
                include_reports = self.settings.get_bool("backup.include_reports", True)
            if include_reports:
                for name in INCLUDED_DIRS:
                    folder = self.data_dir / name
                    if folder.is_dir():
                        shutil.copytree(
                            folder, staging / name, dirs_exist_ok=True, symlinks=False
                        )

            metadata = {
                "backup_type": "penrose_local_backup",
                "created_at": _now().isoformat(),
                "app_version": __version__,
                "db_version": self._db_version(database_path),
                "platform": os.name,
                "include_reports": include_reports,
                "included_dirs": list(INCLUDED_DIRS) if include_reports else [],
                "excluded": list(EXCLUDED),
                "privacy_note": (
                    "Config metadata contains environment variable names only. No plaintext "
                    "passwords, tokens, secret values or device tracking data are included."
                ),
            }
            (staging / "config_metadata.json").write_text(_dumps(metadata), encoding="utf-8")

            files = []
            for path in sorted(staging.rglob("*")):
                if not path.is_file() or path.name == "manifest.json":
                    continue
                relative = path.relative_to(staging).as_posix()
                files.append({
                    "path": relative,
                    "sha256": _sha256_file(path),
                    "size_bytes": path.stat().st_size,
                })
            manifest = {
                "format": "penrose-backup-manifest-v1",
                "created_at": _now().isoformat(),
                "app_version": __version__,
                "db_version": self._db_version(database_path),
                "label": label_redacted,
                "record_count": len(files),
                "files": files,
                "included_dirs": list(INCLUDED_DIRS) if include_reports else [],
                "excluded": list(EXCLUDED),
                "privacy_note": metadata["privacy_note"],
            }
            (staging / "manifest.json").write_text(_dumps(manifest), encoding="utf-8")
            manifest_digest = _sha256_file(staging / "manifest.json")
            os.replace(staging, final)
        except Exception as exc:
            shutil.rmtree(staging, ignore_errors=True)
            self._record(
                "backup.create_failed",
                actor=actor,
                role=role,
                target_type="backup",
                target_id=final.name,
                outcome="failed",
                evidence_ref=str(self.backup_dir),
                error=snippet(str(exc), 240),
            )
            raise

        from app.models.security import BackupRecord

        with session_scope(database_path) as session:
            row = BackupRecord(
                created_at=_now(),
                actor=snippet(actor or "local-user", 120),
                label_redacted=label_redacted,
                package_path=str(final),
                manifest_json=_dumps(manifest),
                checksum_sha256=manifest_digest,
                app_version=__version__,
                db_version=manifest["db_version"],
                status="created",
                notes_redacted=None,
            )
            session.add(row)
            session.flush()
            result = row.to_dict()
        self._record(
            "backup.created",
            actor=actor,
            role=role,
            target_type="backup",
            target_id=str(result["id"]),
            outcome="created",
            evidence_ref=str(final),
            app_version=__version__,
            db_version=manifest["db_version"],
            file_count=manifest["record_count"],
            internal=internal,
        )
        return result

    def _load(self, backup_id):
        from app.models.security import BackupRecord

        with session_scope(self.db_path) as session:
            row = session.get(BackupRecord, int(backup_id))
            if row is None:
                raise ValueError("backup record not found")
            record = row.to_dict()
        package = Path(record["package_path"])
        manifest_path = package / "manifest.json"
        if not package.is_dir() or not manifest_path.is_file():
            return record, None, ["backup package or manifest is missing"]
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return record, None, ["manifest is unreadable"]
        if _sha256_file(manifest_path) != record["checksum_sha256"]:
            return record, manifest, ["manifest checksum does not match stored record"]
        return record, manifest, []

    def validate_backup(self, backup_id, *, actor="local-user", actor_role="administrator"):
        role = self._require(actor_role, "backup.validate")
        record, manifest, issues = self._load(backup_id)
        issues = list(issues)
        checked = 0
        if manifest is not None:
            package = Path(record["package_path"])
            entries = manifest.get("files") or []
            for entry in entries:
                try:
                    relative = _safe_relative(entry.get("path", ""))
                    target = package / relative
                    if not target.is_file():
                        issues.append(f"missing file: {relative.as_posix()}")
                        continue
                    if _sha256_file(target) != entry.get("sha256"):
                        issues.append(f"checksum mismatch: {relative.as_posix()}")
                    if target.stat().st_size != int(entry.get("size_bytes", -1)):
                        issues.append(f"size mismatch: {relative.as_posix()}")
                    checked += 1
                except (ValueError, TypeError, OSError):
                    issues.append("invalid manifest entry")
        result = {
            "status": "verified" if not issues else "failed",
            "backup_id": record["id"],
            "package_path": record["package_path"],
            "expected_files": len(manifest.get("files", [])) if manifest else 0,
            "checked_files": checked,
            "issues": issues[:20],
        }
        self._record(
            "backup.validated",
            actor=actor,
            role=role,
            target_type="backup",
            target_id=str(record["id"]),
            outcome=result["status"],
            evidence_ref=record["package_path"],
            checked_files=checked,
            issue_count=len(issues),
        )
        return result

    def restore_backup(self, backup_id, *, confirm=False, actor="local-user",
                       actor_role="administrator"):
        """Restore only after validation and explicit confirmation.

        A safety backup is always created first. If validation fails, no live
        file is modified.
        """
        role = self._require(actor_role, "backup.restore")
        if confirm is not True:
            self._record(
                "backup.restore_blocked",
                actor=actor,
                role=role,
                target_type="backup",
                target_id=str(backup_id),
                outcome="blocked",
                reason="explicit_confirmation_required",
            )
            return {
                "status": "blocked",
                "reason": "explicit confirm=true is required before restore",
                "live_data_modified": False,
            }
        validation = self.validate_backup(backup_id, actor=actor, actor_role=actor_role)
        if validation["status"] != "verified":
            self._record(
                "backup.restore_blocked",
                actor=actor,
                role=role,
                target_type="backup",
                target_id=str(backup_id),
                outcome="blocked",
                reason="validation_failed",
                issue_count=len(validation["issues"]),
            )
            return {
                "status": "blocked",
                "reason": "backup validation failed",
                "issues": validation["issues"],
                "live_data_modified": False,
            }

        record, manifest, _ = self._load(backup_id)
        package = Path(record["package_path"])
        safety = self.create_backup(
            actor=actor, actor_role=actor_role, label="pre-restore safety", internal=True
        )
        db_replaced = False
        artifacts_replaced = 0
        try:
            dispose_engines(self.db_path)
            staged_db = package / "database.sqlite3"
            if not staged_db.is_file():
                raise ValueError("backup does not contain a database")
            temp_db = self.db_path.with_name(self.db_path.name + ".restore-tmp")
            shutil.copy2(staged_db, temp_db)
            os.replace(temp_db, self.db_path)
            db_replaced = True

            restored_files = 0
            for entry in manifest.get("files", []):
                relative = _safe_relative(entry.get("path", ""))
                if relative.as_posix() in {"manifest.json", "database.sqlite3"}:
                    continue
                source = package / relative
                if not source.is_file():
                    continue
                target = self.data_dir / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                temp_target = target.with_name(target.name + ".restore-tmp")
                shutil.copy2(source, temp_target)
                os.replace(temp_target, target)
                restored_files += 1
                artifacts_replaced = restored_files

            init_db(self.db_path)
            from app.models.security import BackupRecord

            with session_scope(self.db_path) as session:
                restored_row = BackupRecord(
                    created_at=_now(),
                    actor=snippet(actor or "local-user", 120),
                    label_redacted=f"restored from backup {record['id']}"[:160],
                    package_path=str(package),
                    manifest_json=_dumps(manifest),
                    checksum_sha256=record["checksum_sha256"],
                    app_version=str(manifest.get("app_version", __version__)),
                    db_version=str(manifest.get("db_version", "")),
                    status="restored",
                    notes_redacted=f"safety backup {safety['id']}"[:240],
                )
                session.add(restored_row)
                session.flush()
                restored_id = restored_row.id
        except Exception as exc:  # noqa: BLE001 - partial restore must be reported to the caller
            self._record(
                "backup.restore_failed",
                actor=actor,
                role=role,
                target_type="backup",
                target_id=str(backup_id),
                outcome="failed",
                evidence_ref=record["package_path"],
                error=snippet(str(exc), 240),
                safety_backup_id=safety["id"],
                database_replaced=db_replaced,
                artifacts_replaced=artifacts_replaced,
            )
            return {
                "status": "failed",
                "reason": "restore failed after validation; check safety backup",
                "error": snippet(str(exc), 240),
                "safety_backup_id": safety["id"],
                "live_data_modified": db_replaced or artifacts_replaced > 0,
            }

        self._record(
            "backup.restored",
            actor=actor,
            role=role,
            target_type="backup",
            target_id=str(restored_id),
            outcome="restored",
            evidence_ref=record["package_path"],
            source_backup_id=record["id"],
            safety_backup_id=safety["id"],
            restored_files=restored_files,
        )
        return {
            "status": "restored",
            "source_backup_id": record["id"],
            "safety_backup_id": safety["id"],
            "restored_record_id": restored_id,
            "restored_files": restored_files,
            "live_data_modified": True,
        }


__all__ = ["EXCLUDED", "INCLUDED_DIRS", "BackupRestoreService"]
