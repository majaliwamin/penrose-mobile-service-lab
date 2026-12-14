"""Structured, rotating JSON-line logging."""

import json
import logging
import time
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from .config import log_dir

_LOGGER_NAME = "penrose"
_configured = False
ROLLOVER_RETRY_SECONDS = 60


class JsonLineFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "timestamp": datetime.fromtimestamp(record.created, UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for key in ("action", "entity_type", "entity_id", "sha256", "path"):
            value = getattr(record, key, None)
            if value is not None:
                payload[key] = value
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False)


class ResilientRotatingFileHandler(RotatingFileHandler):
    """Rotating handler that keeps writing when the active file is locked.

    On Windows two Penrose workspaces can resolve to the same ``%LOCALAPPDATA%``
    directory. Rotation renames ``penrose.log``, which fails while the other
    process holds it open. The standard handler then reports a logging error for
    every record and writes nothing. Back off, reopen the stream, and keep
    appending until rotation can succeed.
    """

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._rollover_retry_at = 0.0

    def emit(self, record):
        if time.monotonic() >= self._rollover_retry_at:
            try:
                if self.shouldRollover(record):
                    self.doRollover()
            except OSError:
                # Another process holds the log file. Keep appending and retry
                # the rotation later instead of failing every log record.
                self._rollover_retry_at = (
                    time.monotonic() + ROLLOVER_RETRY_SECONDS
                )
                if self.stream is None and not self.delay:
                    try:
                        self.stream = self._open()
                    except OSError:
                        pass
        logging.FileHandler.emit(self, record)


def configure_logging(level=logging.INFO):
    global _configured
    logger = logging.getLogger(_LOGGER_NAME)
    if _configured or logger.handlers:
        return logger

    logger.setLevel(level)
    handler = ResilientRotatingFileHandler(
        log_dir() / "penrose.log", maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(JsonLineFormatter())
    logger.addHandler(handler)
    logger.propagate = False
    _configured = True
    return logger


def get_logger(name=None):
    configure_logging()
    suffix = name or ""
    return logging.getLogger(f"{_LOGGER_NAME}.{suffix}" if suffix else _LOGGER_NAME)
