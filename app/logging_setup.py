"""Never log guest names, emails, phones or other personal data."""

import json
import logging
import re
from contextvars import ContextVar
from datetime import datetime, timezone
from logging.handlers import RotatingFileHandler

from . import config

request_id_var: ContextVar[str | None] = ContextVar("request_id", default=None)

LOGGER_NAME = "hotel_lab"
ALLOWED_FIELDS = (
    "request_id",
    "event",
    "method",
    "path",
    "http_status",
    "duration_ms",
    "reservation_id",
    "payment_id",
    "error_code",
    "message",
)
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


def _utc_iso() -> str:
    now = datetime.now(timezone.utc)
    return now.strftime("%Y-%m-%dT%H:%M:%S.") + f"{now.microsecond // 1000:03d}Z"


def current_request_id(request) -> str:
    return getattr(request.state, "request_id", None) or request_id_var.get() or ""


def clean_request_id(value: str | None) -> str | None:
    if value and _REQUEST_ID_RE.match(value):
        return value
    return None


class JsonLineFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload = {"ts": _utc_iso(), "level": record.levelname}
        data = getattr(record, "lab_fields", {})
        for key in ALLOWED_FIELDS:
            if key == "event":
                payload[key] = data.get(key, "")
            elif data.get(key) is not None:
                payload[key] = data[key]
        if "request_id" not in payload:
            rid = request_id_var.get()
            if rid:
                payload["request_id"] = rid
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"))


def configure_logging() -> None:
    logger = logging.getLogger(LOGGER_NAME)
    logger.setLevel(logging.INFO)
    logger.propagate = False
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        handler.close()

    path = config.log_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    formatter = JsonLineFormatter()

    file_handler = RotatingFileHandler(
        path, maxBytes=5_000_000, backupCount=2, encoding="utf-8"
    )
    file_handler.setFormatter(formatter)
    logger.addHandler(file_handler)

    console_handler = logging.StreamHandler()
    console_handler.setFormatter(formatter)
    logger.addHandler(console_handler)


def log_event(event: str, level: str = "INFO", **fields) -> None:
    logger = logging.getLogger(LOGGER_NAME)
    if not logger.handlers:
        configure_logging()
    data = {"event": event, "request_id": request_id_var.get()}
    for key in ALLOWED_FIELDS:
        if key in fields and fields[key] is not None:
            data[key] = fields[key]
    logger.log(
        getattr(logging, level.upper(), logging.INFO), event, extra={"lab_fields": data}
    )
