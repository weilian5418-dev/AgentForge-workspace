"""Bounded local trace export policy — default no remote OTLP (D18-07)."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

ExportMode = Literal["off", "memory", "otlp_authorized"]


@dataclass
class TraceExportPolicy:
    mode: ExportMode = "memory"
    endpoint: str | None = None
    max_queue_size: int = 2048
    max_export_batch_size: int = 256
    schedule_delay_ms: int = 5000
    export_timeout_ms: int = 5000
    allowed_attribute_keys: frozenset[str] = field(
        default_factory=lambda: frozenset(
            {
                "af.component",
                "af.operation_kind",
                "af.outcome_class",
                "af.reason_code",
                "http.route_template",
            }
        )
    )
    drop_count: int = 0


_POLICY = TraceExportPolicy()
_DROPPED = 0


def build_trace_export_policy(
    *,
    mode: ExportMode = "memory",
    endpoint: str | None = None,
) -> TraceExportPolicy:
    """Remote export requires explicit authorization; never reuse model network exceptions."""
    if mode == "otlp_authorized":
        if not endpoint or not endpoint.startswith(
            ("http://127.0.0.1", "https://127.0.0.1", "http://localhost")
        ):
            # First release: only loopback endpoints admitted without extra config surface.
            raise ValueError("otlp endpoint must be explicitly authorized loopback URL")
    global _POLICY
    _POLICY = TraceExportPolicy(mode=mode, endpoint=endpoint)
    return _POLICY


def current_export_policy() -> TraceExportPolicy:
    return _POLICY


def record_span_drop(reason: str = "queue_full") -> dict[str, Any]:
    global _DROPPED
    _DROPPED += 1
    _POLICY.drop_count = _DROPPED
    from agentforge.evidence.audit import record_observation_drop

    return record_observation_drop(reason=reason, component="trace_exporter")


def dropped_span_count() -> int:
    return _DROPPED


def reset_export_stats_for_tests() -> None:
    global _DROPPED, _POLICY
    _DROPPED = 0
    _POLICY = TraceExportPolicy()
