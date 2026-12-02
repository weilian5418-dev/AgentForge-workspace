"""Bounded operational logs; no request bodies or credentials (D18-03)."""

from __future__ import annotations

import logging
from collections.abc import Mapping, MutableMapping
from typing import Any

import structlog

from agentforge.observability.log_schema import build_log_event, reject_arbitrary_dict
from agentforge.observability.redaction import sanitize_log_event


def _sanitize_processor(
    _logger: Any, _method_name: str, event_dict: MutableMapping[str, Any]
) -> Mapping[str, Any]:
    try:
        reject_arbitrary_dict(dict(event_dict))
    except Exception:
        for banned in ("request", "response", "body", "headers", "env", "stderr", "prompt"):
            event_dict.pop(banned, None)
    return sanitize_log_event(dict(event_dict))


def configure_logging(level: str = "INFO") -> None:
    logging.basicConfig(format="%(message)s", level=level)
    structlog.configure(
        processors=[
            structlog.processors.TimeStamper(fmt="iso", utc=True),
            structlog.stdlib.add_log_level,
            _sanitize_processor,
            structlog.processors.JSONRenderer(),
        ],
        logger_factory=structlog.stdlib.LoggerFactory(),
        cache_logger_on_first_use=True,
    )


def get_logger(name: str = "agentforge") -> Any:
    return structlog.get_logger(name)


def log_event(
    *,
    event_code: str,
    component: str,
    severity: str = "info",
    **kwargs: Any,
) -> None:
    payload = build_log_event(
        event_code=event_code,
        component=component,
        severity=severity,  # type: ignore[arg-type]
        **kwargs,
    )
    logger = get_logger(component)
    method = getattr(logger, severity if severity != "warning" else "warning", logger.info)
    method(
        payload.get("eventCode", event_code),
        **{k: v for k, v in payload.items() if k != "eventCode"},
    )
