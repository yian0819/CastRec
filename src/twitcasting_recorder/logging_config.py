"""Rotating application logging with structured context fields."""

from __future__ import annotations

import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import traceback

from twitcasting_recorder.security import redact_sensitive_text


class CredentialRedactionFilter(logging.Filter):
    """Redact message, exception, and stack text before any handler writes it."""

    def filter(self, record: logging.LogRecord) -> bool:
        try:
            record.msg = redact_sensitive_text(record.getMessage())
            record.args = ()
        except Exception:
            record.msg = "Log message could not be safely formatted"
            record.args = ()
        if record.exc_info:
            rendered = "".join(traceback.format_exception(*record.exc_info))
            record.exc_text = redact_sensitive_text(rendered)
            record.exc_info = None
        elif record.exc_text:
            record.exc_text = redact_sensitive_text(record.exc_text)
        if record.stack_info:
            record.stack_info = redact_sensitive_text(record.stack_info)
        return True


def create_app_logger(data_dir: Path, *, name: str = "twitcasting_recorder") -> logging.Logger:
    logger = logging.getLogger(name)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    if not logger.handlers:
        log_dir = data_dir / "logs"
        log_dir.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(log_dir / "recorder.log", maxBytes=5_000_000,
                                      backupCount=5, encoding="utf-8")
        handler.setFormatter(logging.Formatter(
            "%(asctime)s %(levelname)s %(name)s %(message)s", "%Y-%m-%dT%H:%M:%S"
        ))
        logger.addHandler(handler)
    for handler in logger.handlers:
        if not any(isinstance(item, CredentialRedactionFilter) for item in handler.filters):
            handler.addFilter(CredentialRedactionFilter())
    return logger
