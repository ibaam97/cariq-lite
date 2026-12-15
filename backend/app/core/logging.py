"""Structured JSON logging with a per-request correlation id.

Every log line is one JSON object so CloudWatch Logs Insights can filter on
fields such as ``request_id``. The same ``request_id`` is used as the LangSmith
trace (root run) id for the diagnosis turn, so a log line and a trace can be
matched directly.
"""

import json
import logging
import sys
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

_request_id: ContextVar[str | None] = ContextVar("request_id", default=None)
_STANDARD_ATTRS = frozenset(
    logging.LogRecord("", 0, "", 0, "", (), None).__dict__
) | {"message", "asctime", "taskName", "color_message"}


def bind_request_id(request_id: str | None):
    """Bind the correlation id for the current context; returns a reset token."""
    return _request_id.set(request_id)


def reset_request_id(token) -> None:
    _request_id.reset(token)


def current_request_id() -> str | None:
    return _request_id.get()


def log_event(logger: logging.Logger, event: str, /, **fields: Any) -> None:
    """Emit one structured event; ``fields`` become top-level JSON keys."""
    logger.info(event, extra={"event": event, **fields})


class JsonFormatter(logging.Formatter):
    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, tz=timezone.utc).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", None) or current_request_id(),
        }
        for key, value in record.__dict__.items():
            if key not in _STANDARD_ATTRS and key not in payload:
                payload[key] = value
        if record.exc_info:
            payload["exc_info"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str, separators=(",", ":"))


def _install_record_factory() -> None:
    # Stamp the correlation id when the record is created, so handlers that
    # format later (queues, test capture) still see the request's id.
    base_factory = logging.getLogRecordFactory()
    if getattr(base_factory, "_cariq_request_id", False):
        return

    def factory(*args, **kwargs):
        record = base_factory(*args, **kwargs)
        if getattr(record, "request_id", None) is None:
            record.request_id = current_request_id()
        return record

    factory._cariq_request_id = True
    logging.setLogRecordFactory(factory)


def configure_logging(level: int = logging.INFO) -> None:
    """Route the root and uvicorn loggers through one JSON stdout handler."""
    _install_record_factory()
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter())
    root = logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level)
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = []
        uvicorn_logger.propagate = True
    # The http_request event already records each request with its request_id.
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)
    for noisy in ("botocore", "boto3", "urllib3", "httpx", "httpcore"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
