"""Stable diagnostic codes and safe exception summaries."""
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from enum import Enum
import re

from twitcasting_recorder.security import redact_sensitive_text


class Category(str, Enum):
    AUTH = "AUTH"
    API = "API"
    NETWORK = "NETWORK"
    START = "RECORD_START"
    RECORD = "RECORD_RUNTIME"
    INPUT = "MEDIA_INPUT"
    WORKER = "WORKER"
    STOP = "RECORD_STOP"
    DATABASE = "DATABASE"
    FILESYSTEM = "FILESYSTEM"
    DISK = "DISK"
    MEDIA = "MEDIA_TOOL"
    CANCELLED = "MEDIA_CANCELLED"
    TIMEOUT = "MEDIA_TIMEOUT"
    SHUTDOWN = "SHUTDOWN"
    VALIDATION = "MEDIA_VALIDATION"
    CONFIG = "CONFIG"
    GUI = "GUI"
    INTERNAL = "INTERNAL"


def safe_detail(value: str) -> str:
    value = redact_sensitive_text(value) or ""
    value = re.sub(r"(?i)https?://[^\s<>\"]+", "<url>", value)
    value = re.sub(r"(?i)[A-Z]:[\\/](?:[^\s<>\"]+)", "<path>", value)
    value = re.sub(r"(?i)\b(?:screen_id|broadcast_id|session_id)\s*[:=]\s*[^\s,;]+", "<id>", value)
    return value[:2000]


@dataclass(frozen=True)
class ErrorRecord:
    code: str
    category: str
    message_key: str
    details: str
    timestamp: str
    operation: str
    recoverability: str
    action_key: str
    streamer: str | None = None
    session: str | None = None

    def as_dict(self):
        return asdict(self)


def describe_error(exc: Exception, category=Category.INTERNAL, operation="unknown", *,
                   streamer=None, session=None, transient=False) -> ErrorRecord:
    return ErrorRecord("TCR_" + category.value, category.value, "err_" + category.value.lower(),
                       safe_detail(f"{type(exc).__name__}: {exc}"),
                       datetime.now(timezone.utc).isoformat(), operation,
                       "transient" if transient else "review",
                       "action_retry" if transient else "action_review", streamer, session)


def log_exception(logger, exc, category, operation, *, streamer=None, session=None, transient=False):
    """Log structured context with the original traceback through the redacting handler."""
    record = describe_error(exc, category, operation, streamer=streamer, session=session, transient=transient)
    logger.error("%s operation=%s recoverability=%s streamer=%s session=%s details=%s",
                 record.code, record.operation, record.recoverability,
                 record.streamer or "-", record.session or "-", record.details,
                 exc_info=(type(exc), exc, exc.__traceback__))
    return record
