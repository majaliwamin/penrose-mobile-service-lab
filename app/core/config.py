"""Runtime configuration and safety limits for the firmware workspace."""

import os
from pathlib import Path

APP_NAME = "Penrose Mobile Service Lab"
APP_DATA_DIR_ENV = "PENROSE_DATA_DIR"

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


# Backwards-compatible convenience value; services prefer db_path() so tests
# can override PENROSE_DATA_DIR before creating a session.
DB_PATH = db_path()
