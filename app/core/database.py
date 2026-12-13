"""SQLAlchemy engine and session management.

The application defaults to the local SQLite workspace. A deployment may point
``PENROSE_DATABASE_URL`` at PostgreSQL (or any other SQLAlchemy backend) and the
same models, migrations and services are used. SQLite-specific pragmas are only
applied when the resolved URL is a SQLite URL.

The Phase 7 repository is additive: ``init_db`` uses ``create_all(checkfirst)``
so existing databases and records are preserved. Alembic migrations are
provided for deployments that prefer schema-versioned upgrades.
"""

from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.engine import make_url
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import database_url, db_path

_engines: dict[str, object] = {}
_sessions: dict[str, object] = {}


class Base(DeclarativeBase):
    pass


def engine_url(path=None) -> str:
    """Resolve the engine URL for an explicit SQLite path or the configured DB.

    An explicit ``path`` always means "use this SQLite file" so tests and
    single-workspace tools keep working. ``path=None`` uses
    ``PENROSE_DATABASE_URL`` when set, otherwise the default SQLite workspace.
    """
    if path is not None:
        return f"sqlite:///{Path(path).expanduser().resolve()}"
    return database_url()


def _ensure_sqlite_directory(url):
    try:
        parsed = make_url(url)
    except Exception:  # noqa: BLE001 - a bad URL is reported by create_engine
        return
    if parsed.get_backend_name() != "sqlite":
        return
    database = parsed.database
    if not database or database == ":memory:":
        return
    try:
        Path(database).expanduser().parent.mkdir(parents=True, exist_ok=True)
    except OSError:
        # Leave the failure to create_engine, which reports it with context.
        pass


def get_engine(path=None):
    url = engine_url(path)
    if url not in _engines:
        sqlite = url.startswith("sqlite:")
        if sqlite:
            _ensure_sqlite_directory(url)
        kwargs = {"future": True}
        if sqlite:
            kwargs["connect_args"] = {"check_same_thread": False}
        else:
            kwargs["pool_pre_ping"] = True
        engine = create_engine(url, **kwargs)

        if sqlite:

            @event.listens_for(engine, "connect")
            def _sqlite_pragmas(dbapi_connection, _connection_record):
                cursor = dbapi_connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()

        _engines[url] = engine
        _sessions[url] = sessionmaker(
            bind=engine, expire_on_commit=False, class_=Session
        )
    return _engines[url]


def get_session(path=None):
    url = engine_url(path)
    get_engine(path)
    return _sessions[url]()


@contextmanager
def session_scope(path=None):
    session = get_session(path)
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def init_db(path=None):
    """Create missing tables without touching existing rows."""
    from app.models import audit as _audit  # noqa: F401
    from app.models import device_history as _device_history  # noqa: F401
    from app.models import device_tracking as _device_tracking  # noqa: F401
    from app.models import diagnostics as _diagnostics  # noqa: F401
    from app.models import firmware as _firmware  # noqa: F401
    from app.models import identity_email as _identity_email  # noqa: F401
    from app.models import maintenance as _maintenance  # noqa: F401
    from app.models import pilot as _pilot  # noqa: F401
    from app.models import quality as _quality  # noqa: F401
    from app.models import registration as _registration  # noqa: F401
    from app.models import repair as _repair  # noqa: F401
    from app.models import security as _security  # noqa: F401

    engine = get_engine(path)
    Base.metadata.create_all(engine, checkfirst=True)
    return engine


def dispose_engines(path=None):
    """Close cached engines so Windows can safely replace a database file.

    Phase 11 backup/restore calls this before an atomic restore. New sessions
    recreate the cached engine lazily after the replacement succeeds.
    """
    target = engine_url(path) if path is not None else None
    keys = [target] if target else list(_engines)
    disposed = 0
    for key in keys:
        engine = _engines.pop(key, None)
        _sessions.pop(key, None)
        if engine is not None:
            engine.dispose()
            disposed += 1
    return disposed


__all__ = [
    "Base",
    "db_path",
    "dispose_engines",
    "engine_url",
    "get_engine",
    "get_session",
    "init_db",
    "session_scope",
]
