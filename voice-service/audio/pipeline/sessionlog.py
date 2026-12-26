"""One log file per call."""

from __future__ import annotations

import os
from contextlib import contextmanager
from datetime import datetime
from pathlib import Path
from typing import Any, Iterator

from loguru import logger


@contextmanager
def session_log(log_dir: Path, prefix: str = "call") -> Iterator[Any]:
    """Open one log file for one call, and close it when the call ends."""
    session = datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    path = log_dir / f"{prefix}_{session}.log"
    sink = logger.add(
        path,
        level=os.getenv("LOG_LEVEL", "INFO"),
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <7} | {message}",
        filter=lambda record: record["extra"].get("session") == session,  # keeps calls apart
        encoding="utf-8",
        diagnose=False,  # else a traceback prints variables, phone numbers included
    )
    log = logger.bind(session=session)
    try:
        with logger.contextualize(session=session):
            log.info(f"Session started. Log file: {path}")
            yield log
    except Exception:
        log.exception("Bot crashed")
        raise
    finally:
        logger.remove(sink)
