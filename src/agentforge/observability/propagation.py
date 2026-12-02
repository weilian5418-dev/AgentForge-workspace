"""W3C trace context as association metadata only (D18-07)."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from agentforge.observability.context import CorrelationError, parse_untrusted_traceparent

# Do not put business ACL fields into baggage.
_ALLOWED_BAGGAGE_KEYS = frozenset({"af.component", "af.operation_kind"})


def extract_trace_association(headers: Mapping[str, str]) -> dict[str, str]:
    """Return untrusted association fields — never elevate ACL."""
    out: dict[str, str] = {}
    tp = headers.get("traceparent") or headers.get("Traceparent")
    if tp:
        out["traceparent"] = parse_untrusted_traceparent(tp) or ""
    baggage = headers.get("baggage") or headers.get("Baggage")
    if baggage:
        if len(baggage) > 256:
            raise CorrelationError("header_too_long", "baggage exceeds limit")
        kept: list[str] = []
        for part in baggage.split(","):
            if "=" not in part:
                continue
            name, value = part.split("=", 1)
            name = name.strip().lower()
            if name in {"authorization", "api_token", "password", "secret", "credential"}:
                raise CorrelationError("forbidden_baggage", f"baggage key rejected: {name}")
            if name in _ALLOWED_BAGGAGE_KEYS:
                kept.append(f"{name}={value.strip()[:64]}")
        if kept:
            out["baggage"] = ",".join(kept)
    return out


def inject_traceparent(*, trace_id: str, span_id: str, sampled: bool = True) -> dict[str, str]:
    flags = "01" if sampled else "00"
    return {"traceparent": f"00-{trace_id}-{span_id}-{flags}"}


def envelope_trace_fields(association: Mapping[str, Any] | None) -> dict[str, str]:
    """Safe optional fields for outbox/operation envelopes — not part of idempotency hash."""
    if not association:
        return {}
    out: dict[str, str] = {}
    for key in ("traceparent", "traceId", "spanId", "parentSpanId"):
        val = association.get(key)
        if isinstance(val, str) and 1 <= len(val) <= 128:
            out[key] = val
    return out
