"""Account-scoped phone registration and location ingestion for Find My Phone.

This service stores only Penrose-owned device records and opt-in location updates.
It does not use IMEI, carrier tracking, firmware modification, or Google services.
"""
from __future__ import annotations

import hashlib
import math
import secrets
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path


class FindMyPhoneError(ValueError):
    """A safe, user-correctable Find My Phone request error."""


class FindMyPhoneService:
    PAIRING_TTL_SECONDS = 600
    PAIRING_ATTEMPT_LIMIT = 10
    PAIRING_ATTEMPT_WINDOW_SECONDS = 600
    MAX_ACCURACY_METRES = 100_000

    def __init__(self, db_path):
        if db_path is None:
            from app.core.config import db_path as default_db_path
            db_path = default_db_path()
        self.db_path = str(db_path)
        if self.db_path != ":memory:":
            Path(self.db_path).expanduser().resolve().parent.mkdir(parents=True, exist_ok=True)
        self._init_db()

    def _connect(self):
        db = sqlite3.connect(self.db_path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    @contextmanager
    def _connection(self):
        db = self._connect()
        try:
            with db:
                yield db
        finally:
            db.close()

    def _init_db(self):
        with self._connection() as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS find_my_phone_devices (
                    id TEXT PRIMARY KEY,
                    owner_actor TEXT NOT NULL,
                    label TEXT NOT NULL,
                    manufacturer TEXT NOT NULL DEFAULT '',
                    model TEXT NOT NULL DEFAULT '',
                    platform TEXT NOT NULL DEFAULT 'android',
                    status TEXT NOT NULL DEFAULT 'pending_pairing',
                    pairing_code_hash TEXT,
                    pairing_expires_at INTEGER,
                    agent_token_hash TEXT,
                    agent_version TEXT NOT NULL DEFAULT '',
                    location_permission INTEGER NOT NULL DEFAULT 0,
                    last_seen_at INTEGER,
                    last_latitude REAL,
                    last_longitude REAL,
                    last_accuracy REAL,
                    last_location_at INTEGER,
                    created_at INTEGER NOT NULL,
                    updated_at INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS find_my_phone_locations (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    device_id TEXT NOT NULL REFERENCES find_my_phone_devices(id),
                    latitude REAL NOT NULL,
                    longitude REAL NOT NULL,
                    accuracy REAL,
                    recorded_at INTEGER NOT NULL,
                    received_at INTEGER NOT NULL
                )
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_find_phone_owner
                ON find_my_phone_devices(owner_actor, created_at DESC)
            """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS idx_find_phone_location
                ON find_my_phone_locations(device_id, recorded_at DESC)
            """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS find_my_phone_pair_attempts (
                    attempt_key TEXT PRIMARY KEY,
                    window_started_at INTEGER NOT NULL,
                    attempts INTEGER NOT NULL
                )
            """)

    @staticmethod
    def _hash(value):
        return hashlib.sha256(value.encode("utf-8")).hexdigest()

    @staticmethod
    def _actor(actor):
        value = str(actor or "").strip()
        if not value or len(value) > 200:
            raise FindMyPhoneError("A valid signed-in account is required.")
        return value

    @staticmethod
    def _pairing_code():
        return f"{secrets.randbelow(100_000_000):08d}"

    def register_device(self, *, actor, label, manufacturer="", model=""):
        actor = self._actor(actor)
        label = str(label or "").strip()
        manufacturer = str(manufacturer or "").strip()
        model = str(model or "").strip()
        if not label or len(label) > 80:
            raise FindMyPhoneError("Device name must contain 1–80 characters.")
        if len(manufacturer) > 80 or len(model) > 100:
            raise FindMyPhoneError("Manufacturer or model is too long.")
        now = int(time.time())
        device_id = secrets.token_urlsafe(18)
        code = self._pairing_code()
        with self._connect() as db:
            db.execute("""
                INSERT INTO find_my_phone_devices
                (id, owner_actor, label, manufacturer, model, pairing_code_hash,
                 pairing_expires_at, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """, (device_id, actor, label, manufacturer, model, self._hash(code),
                  now + self.PAIRING_TTL_SECONDS, now, now))
        return {
            "device": self._public_device({
                "id": device_id, "label": label, "manufacturer": manufacturer,
                "model": model, "status": "pending_pairing", "location_permission": 0,
                "last_seen_at": None, "last_latitude": None, "last_longitude": None,
                "last_accuracy": None, "last_location_at": None, "created_at": now,
            }),
            "pairing_code": code,
            "pairing_expires_at": now + self.PAIRING_TTL_SECONDS,
            "pairing_instructions": "Enter this one-time code in the installed Penrose Android agent. It expires in 10 minutes.",
        }

    @staticmethod
    def _public_device(row):
        return {
            "device_id": row["id"],
            "label": row["label"],
            "manufacturer": row["manufacturer"],
            "model": row["model"],
            "status": row["status"],
            "location_permission": bool(row["location_permission"]),
            "last_seen_at": row["last_seen_at"],
            "last_location": (
                {
                    "latitude": row["last_latitude"],
                    "longitude": row["last_longitude"],
                    "accuracy_metres": row["last_accuracy"],
                    "recorded_at": row["last_location_at"],
                } if row["last_latitude"] is not None else None
            ),
            "created_at": row["created_at"],
        }

    def list_devices(self, *, actor):
        actor = self._actor(actor)
        with self._connect() as db:
            rows = db.execute(
                "SELECT * FROM find_my_phone_devices WHERE owner_actor=? ORDER BY created_at DESC",
                (actor,),
            ).fetchall()
        return {"devices": [self._public_device(row) for row in rows]}

    def remove_device(self, *, actor, device_id):
        actor = self._actor(actor)
        with self._connect() as db:
            row = db.execute(
                "SELECT id FROM find_my_phone_devices WHERE id=? AND owner_actor=?",
                (str(device_id), actor),
            ).fetchone()
            if not row:
                raise FindMyPhoneError("Registered device was not found.")
            db.execute("DELETE FROM find_my_phone_locations WHERE device_id=?", (str(device_id),))
            db.execute("DELETE FROM find_my_phone_devices WHERE id=?", (str(device_id),))
        return {"removed": True, "device_id": str(device_id)}

    def pair_agent(self, *, pairing_code, agent_version="", attempt_key="unknown"):
        code = str(pairing_code or "").strip()
        if len(code) != 8 or not code.isdigit():
            raise FindMyPhoneError("Enter the eight-digit pairing code shown in Penrose.")
        now = int(time.time())
        key = self._hash(str(attempt_key or "unknown")[:200])
        # Commit failed attempts before validating the code so an invalid code
        # cannot roll back the rate limit.
        with self._connection() as db:
            row = db.execute(
                "SELECT window_started_at, attempts FROM find_my_phone_pair_attempts WHERE attempt_key=?",
                (key,),
            ).fetchone()
            if row and now - row["window_started_at"] < self.PAIRING_ATTEMPT_WINDOW_SECONDS:
                if row["attempts"] >= self.PAIRING_ATTEMPT_LIMIT:
                    raise FindMyPhoneError("Too many pairing attempts. Wait ten minutes and generate a fresh code.")
                db.execute(
                    "UPDATE find_my_phone_pair_attempts SET attempts=attempts+1 WHERE attempt_key=?",
                    (key,),
                )
            else:
                db.execute("""
                    INSERT INTO find_my_phone_pair_attempts(attempt_key, window_started_at, attempts)
                    VALUES (?, ?, 1)
                    ON CONFLICT(attempt_key) DO UPDATE SET
                        window_started_at=excluded.window_started_at, attempts=1
                """, (key, now))
        token = secrets.token_urlsafe(36)
        with self._connection() as db:
            row = db.execute(
                "SELECT id FROM find_my_phone_devices WHERE pairing_code_hash=? AND pairing_expires_at>=?",
                (self._hash(code), now),
            ).fetchone()
            if not row:
                raise FindMyPhoneError("Pairing code is invalid or expired. Generate a new code from your Penrose account.")
            db.execute("""
                UPDATE find_my_phone_devices
                SET status='paired', pairing_code_hash=NULL, pairing_expires_at=NULL,
                    agent_token_hash=?, agent_version=?, last_seen_at=?, updated_at=?
                WHERE id=?
            """, (self._hash(token), str(agent_version or "")[:40], now, now, row["id"]))
            db.execute("DELETE FROM find_my_phone_pair_attempts WHERE attempt_key=?", (key,))
        return {"paired": True, "device_id": row["id"], "agent_token": token}

    def record_location(self, *, agent_token, latitude, longitude, accuracy=None,
                        recorded_at=None, permission_granted=False):
        token = str(agent_token or "").strip()
        if len(token) < 32:
            raise FindMyPhoneError("A valid paired-agent token is required.")
        try:
            lat, lon = float(latitude), float(longitude)
            acc = None if accuracy is None else float(accuracy)
        except (TypeError, ValueError) as exc:
            raise FindMyPhoneError("Latitude, longitude and accuracy must be numeric.") from exc
        if not math.isfinite(lat) or not -90 <= lat <= 90:
            raise FindMyPhoneError("Latitude must be between -90 and 90.")
        if not math.isfinite(lon) or not -180 <= lon <= 180:
            raise FindMyPhoneError("Longitude must be between -180 and 180.")
        if acc is not None and (not math.isfinite(acc) or not 0 <= acc <= self.MAX_ACCURACY_METRES):
            raise FindMyPhoneError("Location accuracy is outside the accepted range.")
        if permission_granted is not True:
            raise FindMyPhoneError("Location permission must be granted on the phone.")
        now = int(time.time())
        try:
            stamp = int(recorded_at) if recorded_at is not None else now
        except (TypeError, ValueError) as exc:
            raise FindMyPhoneError("recorded_at must be a Unix timestamp.") from exc
        if stamp > now + 300 or stamp < now - 7 * 24 * 3600:
            raise FindMyPhoneError("Location timestamp is outside the accepted seven-day window.")
        with self._connect() as db:
            row = db.execute(
                "SELECT id FROM find_my_phone_devices WHERE agent_token_hash=? AND status IN ('paired', 'online')",
                (self._hash(token),),
            ).fetchone()
            if not row:
                raise FindMyPhoneError("Paired device token is invalid or revoked.")
            device_id = row["id"]
            db.execute("""
                INSERT INTO find_my_phone_locations
                (device_id, latitude, longitude, accuracy, recorded_at, received_at)
                VALUES (?, ?, ?, ?, ?, ?)
            """, (device_id, lat, lon, acc, stamp, now))
            db.execute("""
                UPDATE find_my_phone_devices SET status='online', location_permission=1,
                    last_seen_at=?, last_latitude=?, last_longitude=?, last_accuracy=?,
                    last_location_at=?, updated_at=? WHERE id=?
            """, (now, lat, lon, acc, stamp, now, device_id))
        return {"accepted": True, "device_id": device_id, "received_at": now}

    def agent_heartbeat(self, *, agent_token, permission_granted=False):
        token = str(agent_token or "").strip()
        now = int(time.time())
        with self._connect() as db:
            cur = db.execute("""
                UPDATE find_my_phone_devices SET status=?, location_permission=?,
                    last_seen_at=?, updated_at=?
                WHERE agent_token_hash=? AND status IN ('paired', 'online', 'offline')
            """, ("online" if permission_granted else "permission_required",
                  1 if permission_granted else 0, now, now, self._hash(token)))
            if cur.rowcount != 1:
                raise FindMyPhoneError("Paired device token is invalid or revoked.")
        return {"accepted": True, "last_seen_at": now}
