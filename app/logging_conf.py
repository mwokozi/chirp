# -*- coding: utf-8 -*-
"""Structured JSON logging; every record carries the request's UUIDv7."""
import json  # Serialise records
import logging  # Standard logging
import logging.config  # dictConfig helper
from contextvars import ContextVar  # Per-request storage that survives awaits

request_id_ctx: ContextVar[str] = ContextVar("request_id", default="-")  # Current request id ("-" outside requests)


class RequestIdFilter(logging.Filter):  # Copies the request id onto each record
    def filter(self, record: logging.LogRecord) -> bool:  # Called for every record
        record.request_id = request_id_ctx.get()  # Read the contextvar set by the middleware
        return True  # Never drop records


class JsonFormatter(logging.Formatter):  # One JSON object per line
    def format(self, record: logging.LogRecord) -> str:  # Render a record
        payload = {  # Fields shipped to the log pipeline
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),  # Timestamp
            "level": record.levelname,  # Severity
            "logger": record.name,  # Logger name
            "request_id": getattr(record, "request_id", "-"),  # Correlation id
            "message": record.getMessage(),  # Rendered message
        }
        if record.exc_info:  # Attach tracebacks when present
            payload["exc"] = self.formatException(record.exc_info)  # Formatted traceback
        return json.dumps(payload, ensure_ascii=False)  # Keep UTF-8 characters readable


def configure_logging(level: str = "INFO") -> None:  # Install the logging configuration
    logging.config.dictConfig({  # Declarative configuration
        "version": 1,  # Schema version
        "disable_existing_loggers": False,  # Keep third-party loggers alive
        "filters": {"request_id": {"()": "app.logging_conf.RequestIdFilter"}},  # Register the filter
        "formatters": {"json": {"()": "app.logging_conf.JsonFormatter"}},  # Register the formatter
        "handlers": {"console": {"class": "logging.StreamHandler", "formatter": "json", "filters": ["request_id"], "stream": "ext://sys.stdout"}},  # Stdout handler
        "root": {"level": level, "handlers": ["console"]},  # Root logger
        "loggers": {  # Route uvicorn through our handler
            "uvicorn": {"handlers": [], "propagate": True},  # Server logs
            "uvicorn.error": {"handlers": [], "propagate": True},  # Error logs
            "uvicorn.access": {"handlers": [], "propagate": False, "level": "WARNING"},  # Silenced: middleware logs requests
        },
    })
