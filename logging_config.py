"""Structured logging configuration for the Fall Detection application.

Outputs JSON-formatted logs for easy parsing in CloudWatch, local debugging,
and production monitoring. Both lambda_function.py and streamlit_app/app.py
use this module to emit consistent structured log events.

Usage:
    from logging_config import get_logger
    logger = get_logger("my_component")
    logger.info("user_login_attempt", {"username": "admin", "result": "success"})
"""

from __future__ import annotations

import json
import logging
import os
import re
import sys
from datetime import datetime, timezone
from typing import Any, Dict, Optional


_SENSITIVE_KEY = re.compile(r"password|passwd|secret|token|authorization|cookie|api.?key|credential", re.I)


def redact_sensitive(value: Any, key: str = "") -> Any:
    """Return JSON-safe data with common credentials and session secrets removed."""
    if _SENSITIVE_KEY.search(key):
        return "[REDACTED]"
    if isinstance(value, dict):
        return {str(k): redact_sensitive(v, str(k)) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [redact_sensitive(item) for item in value]
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    return value


class StructuredFormatter(logging.Formatter):
    """Formats log records as JSON with consistent fields."""

    def format(self, record: logging.LogRecord) -> str:
        log_entry: Dict[str, Any] = {
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }

        if getattr(record, "event", None) is not None:
            event = record.event
            log_entry["event"] = sorted(event) if isinstance(event, (set, frozenset)) else event
        if hasattr(record, "details"):
            log_entry["details"] = redact_sensitive(record.details)
        if hasattr(record, "component"):
            log_entry["component"] = record.component

        if record.exc_info:
            log_entry["exception"] = self.formatException(record.exc_info)

        return json.dumps(redact_sensitive(log_entry), ensure_ascii=False, default=str)


class StructuredLogRecord(logging.LogRecord):
    """Custom LogRecord that supports structured event/details fields."""

    def __init__(self, *args: Any, **kwargs: Any):
        self.event: Optional[str] = kwargs.pop("event", None)
        self.details: Optional[Dict[str, Any]] = kwargs.pop("details", None)
        self.component: Optional[str] = kwargs.pop("component", None)
        super().__init__(*args, **kwargs)


class StructuredLogger(logging.Logger):
    """Logger subclass that supports structured logging with event/details."""

    def makeRecord(
        self,
        name: str,
        level: int,
        fn: str,
        lno: int,
        msg: str,
        args: Any,
        exc_info: Any,
        func: Optional[str] = None,
        extra: Optional[Dict[str, Any]] = None,
        sinfo: Optional[str] = None,
    ) -> logging.LogRecord:
        return super().makeRecord(
            name, level, fn, lno, msg, args, exc_info, func=func, extra=extra, sinfo=sinfo
        )

    def _log_with_structure(
        self,
        level: int,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        args: Any = None,
        exc_info: Any = None,
        extra: Optional[Dict[str, Any]] = None,
    ) -> None:
        if extra is None:
            extra = {}
        if event is not None:
            extra["event"] = event
        if details is not None:
            extra["details"] = details
        if component is not None:
            extra["component"] = component
        super()._log(level, msg, args, exc_info=exc_info, extra=extra)

    def info(
        self,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._log_with_structure(
            logging.INFO, msg, event=event, details=details,
            component=component, args=args, **kwargs,
        )

    def warning(
        self,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._log_with_structure(
            logging.WARNING, msg, event=event, details=details,
            component=component, args=args, **kwargs,
        )

    def error(
        self,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._log_with_structure(
            logging.ERROR, msg, event=event, details=details,
            component=component, args=args, **kwargs,
        )

    def debug(
        self,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        self._log_with_structure(
            logging.DEBUG, msg, event=event, details=details,
            component=component, args=args, **kwargs,
        )

    def exception(
        self,
        msg: str,
        event: Optional[str] = None,
        details: Optional[Dict[str, Any]] = None,
        component: Optional[str] = None,
        *args: Any,
        **kwargs: Any,
    ) -> None:
        kwargs["exc_info"] = True
        self._log_with_structure(
            logging.ERROR, msg, event=event, details=details,
            component=component, args=args, **kwargs,
        )


# Register the custom logger class
logging.setLoggerClass(StructuredLogger)


def get_logger(name: str) -> StructuredLogger:
    """Get or create a structured logger with the given name."""
    logger = logging.getLogger(name)
    if not isinstance(logger, StructuredLogger):
        logger = StructuredLogger(name, logger.level)
        logging.Logger.manager.loggerDict[name] = logger
    return logger


def configure_logging(level: str = "INFO") -> None:
    """Configure root logging with structured JSON output."""
    root_logger = logging.getLogger()
    root_logger.setLevel(getattr(logging, level.upper(), logging.INFO))

    for handler in root_logger.handlers[:]:
        root_logger.removeHandler(handler)

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(StructuredFormatter())
    root_logger.addHandler(handler)
