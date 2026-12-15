"""Runtime configuration and safety limits for the firmware workspace."""

import os
from pathlib import Path

APP_NAME = "Penrose Mobile Service Lab"
APP_DATA_DIR_ENV = "PENROSE_DATA_DIR"
DATABASE_URL_ENV = "PENROSE_DATABASE_URL"
DEV_NO_AUTH_ENV = "PENROSE_DEV_NO_AUTH"

def dev_no_auth_enabled(environ=None) -> bool:
    """Whether the explicit open-source development no-login bypass is on.

    This is intended only for local development of a fresh checkout. It must
    never be enabled on a shared or production installation; when enabled every
    unauthenticated local request is treated as an administrator.
    """
    environ = os.environ if environ is None else environ
    return str(environ.get(DEV_NO_AUTH_ENV, "")).strip().lower() in {
        "1", "true", "yes", "on"
    }


HASH_CHUNK_SIZE = 1024 * 1024
MAX_ARCHIVE_ENTRIES = 50_000
MAX_SINGLE_ENTRY_BYTES = 4 * 1024**3
MAX_TOTAL_EXTRACT_BYTES = 8 * 1024**3
MAX_COMPRESSION_RATIO = 250
MAX_GZ_OUTPUT_BYTES = 4 * 1024**3


def data_dir() -> Path:
    override = os.environ.get(APP_DATA_DIR_ENV)
    if override:
        path = Path(override).expanduser()
    elif os.name == "nt":
        local = os.environ.get("LOCALAPPDATA")
        path = Path(local) / "Penrose" / "MobileServiceLab" if local else Path.home() / ".penrose-mobile-service-lab"
    else:
        path = Path.home() / ".penrose-mobile-service-lab"
    path.mkdir(parents=True, exist_ok=True)
    return path


def log_dir() -> Path:
    path = data_dir() / "logs"
    path.mkdir(parents=True, exist_ok=True)
    return path


def db_path() -> Path:
    return data_dir() / "firmware_repository.sqlite3"


def database_url() -> str:
    """Return the SQLAlchemy URL for the application database.

    SQLite remains the zero-configuration default. Set
    ``PENROSE_DATABASE_URL`` to point at PostgreSQL (or another SQLAlchemy
    backend):

        postgresql://user:password@host:5432/penrose

    The bare ``postgres://`` and ``postgresql://`` schemes are rewritten to use
    the ``psycopg`` driver (v3), which is the optional ``postgres`` extra.
    """
    override = os.environ.get(DATABASE_URL_ENV)
    if override and override.strip():
        url = override.strip()
        if url.startswith("postgres://"):
            url = "postgresql+psycopg://" + url[len("postgres://"):]
        elif url.startswith("postgresql://"):
            url = "postgresql+psycopg://" + url[len("postgresql://"):]
        return url
    return f"sqlite:///{db_path()}"


# Backwards-compatible convenience value; services prefer db_path() so tests
# can override PENROSE_DATA_DIR before creating a session.
DB_PATH = db_path()
