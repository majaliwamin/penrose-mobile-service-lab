"""Phase 26: SQLite- and PostgreSQL-compatible remote email registration."""

import json
import sqlite3
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
from sqlalchemy import inspect

from app.api.server import build_server
from app.core.config import database_url
from app.core.database import engine_url, get_engine, get_session, init_db
from app.models.registration import EmailRegistration
from app.services.registration import (
    RegistrationError,
    RegistrationNotFound,
    RegistrationRateLimited,
    RegistrationService,
    normalise_email,
)

ROOT = Path(__file__).resolve().parents[1]
PASSWORD = "CorrectHorseBattery9!"


def request(base, path, payload=None, token=None, method=None):
    headers = {"Content-Type": "application/json"}
    if token:
        headers["X-Session-Token"] = token
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        base + path,
        data=data,
        method=method or ("POST" if data is not None else "GET"),
        headers=headers,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as response:
            return response.status, json.loads(response.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


@pytest.fixture
def api(tmp_path):
    db = tmp_path / "registration.sqlite3"
    server = build_server("127.0.0.1", 0, str(db))
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{server.server_address[1]}"
    server.shutdown()
    server.server_close()
    thread.join(timeout=2)


# ---------------------------------------------------------------- validation
@pytest.mark.parametrize(
    "raw,expected,domain",
    [
        ("User@Example.COM", "user@example.com", "example.com"),
        ("  tech+lab@sub.example.co.uk  ", "tech+lab@sub.example.co.uk", "sub.example.co.uk"),
        ("a.b@Example.com", "a.b@example.com", "example.com"),
    ],
)
def test_normalise_email_accepts_and_lowercases(raw, expected, domain):
    assert normalise_email(raw) == (expected, domain)


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "not-an-email",
        "@example.com",
        "user@",
        "user@@example.com",
        "user@example",
        "user@.example.com",
        "user@example..com",
        ".user@example.com",
        "user.@example.com",
        "user@example.c",
        "user@example.123",
        "user name@example.com",
        None,
    ],
)
def test_normalise_email_rejects_invalid_values(raw):
    with pytest.raises(RegistrationError):
        normalise_email(raw)


# -------------------------------------------------------------- SQLite path
def test_sqlite_storage_is_idempotent_and_redacted(tmp_path):
    db = tmp_path / "reg.sqlite3"
    service = RegistrationService(db)

    with pytest.raises(RegistrationError):
        service.submit(email="user@example.com", consent=False)

    first = service.submit(
        email="User@Example.com",
        consent=True,
        notes="call me at alt@example.com",
        client="127.0.0.1|test-agent",
    )
    assert first["created"] is True

    second = service.submit(email="user@example.com", consent=True)
    assert second["created"] is False
    assert second["id"] == first["id"]

    with get_session(db) as session:
        rows = session.query(EmailRegistration).all()
        assert len(rows) == 1
        row = rows[0]
        assert row.email == "user@example.com"
        assert row.email_domain == "example.com"
        assert row.status == "pending"
        assert row.consent is True
        assert "alt@example.com" not in (row.notes_redacted or "")
        assert "[EMAIL_REDACTED]" in (row.notes_redacted or "")
        assert row.client_hash and len(row.client_hash) == 32


def test_verify_archive_and_stats(tmp_path):
    service = RegistrationService(tmp_path / "reg.sqlite3")
    one = service.submit(email="one@example.com", consent=True)
    service.submit(email="two@other.org", consent=True, source="web")

    verified = service.verify(one["id"])
    assert verified["status"] == "verified"
    assert verified["verified_at"]

    archived = service.archive(one["id"])
    assert archived["status"] == "archived"

    stats = service.stats()
    assert stats["total"] == 2
    assert stats["by_status"]["archived"] == 1
    assert stats["by_status"]["pending"] == 1
    assert {item["domain"] for item in stats["top_domains"]} == {
        "example.com",
        "other.org",
    }

    with pytest.raises(RegistrationNotFound):
        service.verify(9999)


def test_rate_limit_is_per_client(tmp_path):
    service = RegistrationService(
        tmp_path / "reg.sqlite3", rate_limit=2, rate_window_seconds=60
    )
    service.submit(email="a@example.com", consent=True, client="client-a")
    service.submit(email="b@example.com", consent=True, client="client-a")
    with pytest.raises(RegistrationRateLimited):
        service.submit(email="c@example.com", consent=True, client="client-a")
    # A different client is unaffected.
    service.submit(email="d@example.com", consent=True, client="client-b")


# ------------------------------------------------------------ backend switch
def test_database_url_rewrites_postgres_scheme(monkeypatch):
    monkeypatch.setenv("PENROSE_DATABASE_URL", "postgres://u:p@db:5432/penrose")
    assert database_url() == "postgresql+psycopg://u:p@db:5432/penrose"
    monkeypatch.setenv("PENROSE_DATABASE_URL", "postgresql://u:p@db/penrose")
    assert database_url() == "postgresql+psycopg://u:p@db/penrose"


def test_explicit_sqlite_paths_still_win(monkeypatch, tmp_path):
    monkeypatch.setenv("PENROSE_DATABASE_URL", "postgresql://u:p@db/penrose")
    target = tmp_path / "explicit.sqlite3"
    assert engine_url(target).startswith("sqlite:///")
    assert str(target) in engine_url(target)


def test_init_db_creates_registration_table_on_sqlite(tmp_path):
    db = tmp_path / "schema.sqlite3"
    init_db(db)
    tables = set(inspect(get_engine(db)).get_table_names())
    assert "email_registrations" in tables
    assert "tracked_devices" in tables
    assert "carrier_trace_requests" in tables


# --------------------------------------------------------------- migration
def test_migration_009_is_additive_and_follows_008():
    migration = (ROOT / "alembic/versions/009_email_registrations.py").read_text(
        encoding="utf-8"
    )
    assert 'revision = "009_email_registrations"' in migration
    assert 'down_revision = "008_device_history"' in migration
    assert "op.drop_column" not in migration
    assert "op.alter_column" not in migration
    assert "email_registrations" in migration


def test_alembic_upgrade_creates_registration_table(tmp_path):
    from alembic.config import Config

    from alembic import command

    db = tmp_path / "migrated.sqlite3"
    config = Config(str(ROOT / "alembic.ini"))
    config.attributes["url"] = f"sqlite:///{db}"
    command.upgrade(config, "head")

    with sqlite3.connect(db) as connection:
        version = connection.execute(
            "SELECT version_num FROM alembic_version LIMIT 1"
        ).fetchone()[0]
        tables = {
            row[0]
            for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
    assert version == "011_imei_carrier_tracking"
    assert "email_registrations" in tables
    assert "tracked_devices" in tables
    assert "carrier_trace_requests" in tables


# ---------------------------------------------------------------- HTTP flow
def test_public_submission_and_admin_moderation(api):
    status, payload = request(
        api,
        "/api/registrations",
        {
            "email": "Remote.User@Example.com",
            "consent": True,
            "notes": "contact alt@example.com",
        },
    )
    assert status == 202
    assert payload == {"status": "accepted", "registration": {"status": "pending"}}

    # Duplicate response is byte-for-byte identical: no enumeration oracle.
    status, duplicate = request(
        api, "/api/registrations", {"email": "remote.user@example.com", "consent": True}
    )
    assert status == 202 and duplicate == payload

    status, _ = request(
        api, "/api/registrations", {"email": "bad@example.com", "consent": False}
    )
    assert status == 400

    status, _ = request(api, "/api/registrations", {"email": "bad", "consent": True})
    assert status == 400

    # Admin listing is closed before the first user exists.
    status, _ = request(api, "/api/registrations")
    assert status == 403

    status, payload = request(
        api, "/api/auth/bootstrap", {"username": "admin", "password": PASSWORD}
    )
    assert status == 201
    token = payload["token"]

    status, payload = request(api, "/api/registrations", token=token)
    assert status == 200
    assert payload["count"] == 1
    registration = payload["registrations"][0]
    assert registration["email"] == "remote.user@example.com"
    assert registration["status"] == "pending"
    assert "[EMAIL_REDACTED]" in (registration["notes_redacted"] or "")
    assert "alt@example.com" not in json.dumps(payload)
    assert payload["stats"]["total"] == 1

    status, payload = request(
        api,
        f"/api/registrations/{registration['id']}/verify",
        {},
        token=token,
    )
    assert status == 200 and payload["status"] == "verified"

    status, payload = request(api, "/api/registrations/capabilities")
    assert status == 200
    assert payload["sqlite_compatible"] is True
    assert payload["postgres_supported"] is True

    status, payload = request(api, "/api/registrations/stats", token=token)
    assert status == 200 and payload["by_status"]["verified"] == 1


def test_technician_cannot_moderate(api):
    status, payload = request(
        api, "/api/auth/bootstrap", {"username": "admin", "password": PASSWORD}
    )
    assert status == 201
    admin_token = payload["token"]

    status, _ = request(
        api,
        "/api/admin/users",
        {"username": "tech", "password": "AnotherStrongPass9!", "role": "technician"},
        token=admin_token,
    )
    assert status == 201

    status, payload = request(
        api, "/api/auth/login", {"username": "tech", "password": "AnotherStrongPass9!"}
    )
    assert status == 200
    tech_token = payload["token"]

    status, _ = request(api, "/api/registrations", token=tech_token)
    assert status == 403

    status, payload = request(
        api, "/api/registrations", {"email": "tech-view@example.com", "consent": True}
    )
    assert status == 202
    status, listing = request(api, "/api/registrations", token=admin_token)
    registration_id = listing["registrations"][0]["id"]
    status, _ = request(
        api,
        f"/api/registrations/{registration_id}/verify",
        {},
        token=tech_token,
    )
    assert status == 403
