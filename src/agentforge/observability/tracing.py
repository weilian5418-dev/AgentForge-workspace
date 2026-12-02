"""Short operation spans + async links — not business authority (D18-07)."""

from __future__ import annotations

from collections.abc import Iterator, Mapping
from contextlib import contextmanager
from typing import Any

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import (
    SimpleSpanProcessor,
    SpanExporter,
    SpanExportResult,
)
from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
from opentelemetry.trace import Link, Span, SpanKind, Status, StatusCode

from agentforge.observability.exporters import (
    current_export_policy,
    record_span_drop,
)

_PROVIDER: TracerProvider | None = None
_MEMORY_SPANS: list[dict[str, Any]] = []
_MAX_MEMORY = 512


class _BoundedMemoryExporter(SpanExporter):
    def export(self, spans: Any) -> SpanExportResult:
        policy = current_export_policy()
        for span in spans:
            if len(_MEMORY_SPANS) >= policy.max_queue_size:
                record_span_drop("queue_full")
                continue
            attrs = {
                k: v
                for k, v in dict(span.attributes or {}).items()
                if k in policy.allowed_attribute_keys
            }
            # Never keep payload-like attributes
            for banned in ("prompt", "body", "authorization", "api_key", "stderr"):
                attrs.pop(banned, None)
            _MEMORY_SPANS.append(
                {
                    "name": span.name,
                    "traceId": format(span.context.trace_id, "032x"),
                    "spanId": format(span.context.span_id, "016x"),
                    "attributes": attrs,
                    "status": span.status.status_code.name if span.status else "UNSET",
                }
            )
            if len(_MEMORY_SPANS) > _MAX_MEMORY:
                del _MEMORY_SPANS[: len(_MEMORY_SPANS) - _MAX_MEMORY]
        return SpanExportResult.SUCCESS

    def shutdown(self) -> None:
        return None


def ensure_tracer_provider() -> TracerProvider:
    global _PROVIDER
    if _PROVIDER is not None:
        return _PROVIDER
    resource = Resource.create(
        {
            "service.name": "agentforge",
            "service.namespace": "local",
        }
    )
    provider = TracerProvider(
        resource=resource,
        sampler=ParentBased(ALWAYS_ON),
    )
    # Simple processor + memory only by default — no remote OTLP.
    provider.add_span_processor(SimpleSpanProcessor(_BoundedMemoryExporter()))
    trace.set_tracer_provider(provider)
    _PROVIDER = provider
    return provider


def get_tracer(name: str = "agentforge") -> trace.Tracer:
    ensure_tracer_provider()
    return trace.get_tracer(name)


def _safe_attrs(attributes: Mapping[str, Any] | None) -> dict[str, Any]:
    policy = current_export_policy()
    out: dict[str, Any] = {}
    for key, value in (attributes or {}).items():
        if key not in policy.allowed_attribute_keys:
            continue
        if isinstance(value, (str, int, float, bool)):
            if isinstance(value, str) and len(value) > 128:
                value = value[:125] + "..."
            out[key] = value
    return out


@contextmanager
def start_operation_span(
    name: str,
    *,
    component: str,
    operation_kind: str,
    attributes: Mapping[str, Any] | None = None,
    kind: SpanKind = SpanKind.INTERNAL,
) -> Iterator[Span]:
    """Short span for a real step — never an all-day Run span."""
    tracer = get_tracer()
    attrs = {
        "af.component": component,
        "af.operation_kind": operation_kind,
        **_safe_attrs(attributes),
    }
    with tracer.start_as_current_span(name, kind=kind, attributes=attrs) as span:
        try:
            yield span
        except Exception as exc:
            span.set_status(Status(StatusCode.ERROR, str(type(exc).__name__)))
            # Do not record exception payload / repr with secrets.
            span.set_attribute("af.reason_code", type(exc).__name__)
            raise


def link_async_operation(
    *,
    parent_trace_id: str,
    parent_span_id: str,
    name: str,
    component: str,
    operation_kind: str,
) -> Span:
    """Create a follow-up short span linked to a prior async boundary."""
    tracer = get_tracer()
    try:
        trace_id_int = int(parent_trace_id, 16)
        span_id_int = int(parent_span_id, 16)
    except ValueError as exc:
        raise ValueError("invalid parent trace/span id") from exc
    ctx = trace.SpanContext(
        trace_id=trace_id_int,
        span_id=span_id_int,
        is_remote=True,
        trace_flags=trace.TraceFlags(0x01),
    )
    link = Link(ctx)
    span = tracer.start_span(
        name,
        kind=SpanKind.INTERNAL,
        links=[link],
        attributes={
            "af.component": component,
            "af.operation_kind": operation_kind,
        },
    )
    return span


def memory_span_snapshot() -> list[dict[str, Any]]:
    return list(_MEMORY_SPANS)


def reset_memory_spans_for_tests() -> None:
    _MEMORY_SPANS.clear()
