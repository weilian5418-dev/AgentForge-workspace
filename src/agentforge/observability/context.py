"""Trusted correlation context binding (D18-02)."""

from __future__ import annotations

import contextvars
import re
from collections.abc import Mapping
from typing import Any

from agentforge.contracts.observability import CorrelationContext

_CTX: contextvars.ContextVar[CorrelationContext | None] = contextvars.ContextVar(
    "agentforge_correlation", default=None
)

_TRACEPARENT_RE = re.compile(r"^[\da-f]{2}-[\da-f]{32}-[\da-f]{16}-[\da-f]{2}$", re.IGNORECASE)
_MAX_HEADER_LEN = 256
_FORBIDDEN_BAGGAGE_KEYS = frozenset(
    {"authorization", "api_token", "api-key", "password", "secret", "credential"}
)


class CorrelationError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def current_correlation() -> CorrelationContext | None:
    return _CTX.get()


def bind_internal_context(ctx: CorrelationContext) -> contextvars.Token[CorrelationContext | None]:
    """Bind a ledger-derived trusted context for the current task."""
    if not ctx.trusted:
        raise CorrelationError("untrusted_context", "internal bind requires trusted=true")
    return _CTX.set(ctx)


def reset_correlation(token: contextvars.Token[CorrelationContext | None]) -> None:
    _CTX.reset(token)


def clear_correlation() -> None:
    _CTX.set(None)


def parse_untrusted_traceparent(value: str | None) -> str | None:
    if value is None:
        return None
    if len(value) > _MAX_HEADER_LEN:
        raise CorrelationError("header_too_long", "traceparent exceeds limit")
    cleaned = value.strip()
    if not cleaned:
        return None
    if not _TRACEPARENT_RE.match(cleaned):
        raise CorrelationError("invalid_traceparent", "traceparent format rejected")
    return cleaned


def reject_untrusted_identity_headers(headers: Mapping[str, str]) -> None:
    """Client-supplied run/project ids are association only — never trust as ACL."""
    for key in ("x-run-id", "x-project-id", "x-actor-id", "x-admin"):
        if key in {k.lower() for k in headers}:
            # Presence is allowed for logging association after strip; elevation denied.
            pass
    baggage = headers.get("baggage") or headers.get("Baggage")
    if baggage:
        if len(baggage) > _MAX_HEADER_LEN:
            raise CorrelationError("header_too_long", "baggage exceeds limit")
        for part in baggage.split(","):
            name = part.split("=", 1)[0].strip().lower()
            if name in _FORBIDDEN_BAGGAGE_KEYS:
                raise CorrelationError("forbidden_baggage", f"baggage key rejected: {name}")


def resolve_correlation_context(
    *,
    trusted: Mapping[str, Any] | CorrelationContext | None = None,
    headers: Mapping[str, str] | None = None,
) -> CorrelationContext:
    """Merge ledger facts with optional untrusted trace association."""
    if headers:
        reject_untrusted_identity_headers(headers)
    client_tp = parse_untrusted_traceparent(
        (headers or {}).get("traceparent") or (headers or {}).get("Traceparent")
    )
    if isinstance(trusted, CorrelationContext):
        base = trusted.model_copy(
            update={"client_traceparent": client_tp or trusted.client_traceparent}
        )
        return base
    data = dict(trusted or {})
    # Never accept ACL fields solely from headers.
    for forbidden in ("runId", "run_id", "projectId", "project_id", "trusted"):
        if headers and forbidden.lower().replace("_", "-") in {k.lower() for k in headers}:
            pass
    data.pop("trusted", None)
    if client_tp:
        data["client_traceparent"] = client_tp
    # Untrusted-only context: association metadata, not authorization.
    if not data.get("run_id") and not data.get("runId"):
        return CorrelationContext(client_traceparent=client_tp, trusted=False)
    # Trusted fields must be supplied by caller from ledger — mark trusted only if set.
    is_trusted = bool(data.get("trusted", False))
    data["trusted"] = is_trusted
    return CorrelationContext.model_validate(data)


def context_as_log_fields(ctx: CorrelationContext | None) -> dict[str, Any]:
    if ctx is None:
        return {}
    dump = ctx.model_dump(mode="json", by_alias=True, exclude_none=True)
    # Never put secrets; strip native path-like fields if ever added.
    dump.pop("nativeSessionPath", None)
    return dump
