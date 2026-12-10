"""SQLAlchemy engine and session management.

The Phase 7 repository is additive: ``init_db`` uses ``create_all(checkfirst)``
so existing databases and records are preserved. Alembic migrations are
provided for deployments that prefer schema-versioned upgrades.
"""

from contextlib import contextmanager
from pathlib import Path

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, Session, sessionmaker

from .config import db_path

_engines: dict[str, object] = {}
_sessions: dict[str, object] = {}


class Base(DeclarativeBase):
    pass


def _engine_key(path):
    return str(Path(path).expanduser().resolve())


def get_engine(path=None):
    target = _engine_key(path or db_path())
    if target not in _engines:
        engine = create_engine(
            f"sqlite:///{target}",
            connect_args={"check_same_thread": False},
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _sqlite_pragmas(dbapi_connection, _connection_record):
            cursor = dbapi_connection.cursor()
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.close()

        _engines[target] = engine
        _sessions[target] = sessionmaker(bind=engine, expire_on_commit=False, class_=Session)
    return _engines[target]


def get_session(path=None):
    target = _engine_key(path or db_path())
    get_engine(target)
    return _sessions[target]()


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
    from app.models import diagnostics as _diagnostics  # noqa: F401
    from app.models import instruments as _instruments  # noqa: F401
    from app.models import firmware as _firmware  # noqa: F401
    from app.models import maintenance as _maintenance  # noqa: F401
    from app.models import pilot as _pilot  # noqa: F401
    from app.models import quality as _quality  # noqa: F401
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
    target = _engine_key(path) if path else None
    keys = [target] if target else list(_engines)
    disposed = 0
    for key in keys:
        engine = _engines.pop(key, None)
        _sessions.pop(key, None)
        if engine is not None:
            engine.dispose()
            disposed += 1
    return disposed
