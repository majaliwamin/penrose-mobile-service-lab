"""The rotating log handler must survive a log file held by another process."""

from __future__ import annotations

import json
import logging

from app.core.logging import JsonLineFormatter, ResilientRotatingFileHandler


def _record(message):
    return logging.LogRecord(
        name="penrose.test",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg=message,
        args=(),
        exc_info=None,
    )


def test_rollover_failure_keeps_writing_and_backs_off(tmp_path):
    target = tmp_path / "penrose.log"
    handler = ResilientRotatingFileHandler(
        target, maxBytes=1, backupCount=3, encoding="utf-8"
    )
    handler.setFormatter(JsonLineFormatter())
    attempts = []

    def locked_rollover():
        attempts.append(True)
        handler.stream.close()
        handler.stream = None
        raise PermissionError(32, "another process holds the log file")

    handler.doRollover = locked_rollover
    try:
        for index in range(5):
            handler.emit(_record(f"record {index}"))
        lines = target.read_text(encoding="utf-8").splitlines()
    finally:
        handler.close()

    assert len(attempts) == 1
    assert len(lines) == 5
    assert [json.loads(line)["message"] for line in lines] == [
        f"record {index}" for index in range(5)
    ]
