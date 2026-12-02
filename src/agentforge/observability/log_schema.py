"""Bounded structured log event schema (D18-03)."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any, Literal

from agentforge.contracts.observability import CorrelationContext, LogEventContract
from agentforge.observability.context import context_as_log_fields, current_correlation
from agentforge.observability.redaction import sanitize_log_event

ALLOWED_TOP_LEVEL = frozenset(
    {
        "event_code",
        "eventCode",
        "severity",
        "component",
        "occurred_at",
        "occurredAt",
        "correlation",
        "reason_code",
        "reasonCode",
        "duration_ms",
        "durationMs",
        "byte_count",
        "byteCount",
        "count",
        "summary",
        "redaction_policy_version",
        "redactionPolicyVersion",
    }
)


class LogSchemaError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def build_log_event(
    *,
    event_code: str,
    component: str,
    severity: Literal["debug", "info", "warning", "error"] = "info",
    reason_code: str | None = None,
    duration_ms: int | None = None,
    byte_count: int | None = None,
    count: int | None = None,
    summary: str | None = None,
    correlation: CorrelationContext | None = None,
) -> dict[str, Any]:
    corr = correlation if correlation is not None else current_correlation()
    event = LogEventContract(
        event_code=event_code,
        severity=severity,
        component=component,
        occurred_at=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        correlation=corr,
        reason_code=reason_code,
        duration_ms=duration_ms,
        byte_count=byte_count,
        count=count,
        summary=summary,
    )
    raw = event.model_dump(mode="json", by_alias=True, exclude_none=True)
    if corr is not None:
        raw["correlation"] = context_as_log_fields(corr)
    return sanitize_log_event(raw)


def reject_arbitrary_dict(payload: dict[str, Any]) -> None:
    """Refuse dumping unrestricted request/response dicts to logs."""
    for key in payload:
        if key not in ALLOWED_TOP_LEVEL and key not in {
            "level",
            "timestamp",
            "event",
            "logger",
        }:
            # Nested bodies
            if key in {"request", "response", "body", "headers", "env", "payload", "stderr"}:
                raise LogSchemaError("forbidden_field", f"log field rejected: {key}")
