"""Structured, rotating JSON-line logging."""

import json
import logging
from datetime import UTC, datetime
from logging.handlers import RotatingFileHandler

from .config import log_dir

_LOGGER_NAME = "penrose"
_configured = False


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


def configure_logging(level=logging.INFO):
    global _configured
    logger = logging.getLogger(_LOGGER_NAME)
    if _configured or logger.handlers:
        return logger

    logger.setLevel(level)
    handler = RotatingFileHandler(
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
