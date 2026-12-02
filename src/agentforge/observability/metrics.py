"""Finite-label Prometheus metrics (D18-08)."""

from __future__ import annotations

import time
from collections.abc import Iterator
from contextlib import contextmanager

from prometheus_client import (
    CollectorRegistry,
    Counter,
    Gauge,
    Histogram,
    generate_latest,
)

# Controlled enumerations only — never runId/session/path as labels.
COMPONENT_LABELS = (
    "api",
    "worker",
    "driver",
    "runner",
    "adapter",
    "queue",
    "outbox",
    "db",
    "evidence",
    "cleanup",
    "other",
)
OUTCOME_LABELS = ("success", "error", "timeout", "canceled", "unknown", "other")
OPERATION_KIND_LABELS = (
    "http_short",
    "outbox_dispatch",
    "queue_claim",
    "adapter_operation",
    "message_delivery",
    "model_call",
    "runner_operation",
    "tool_call",
    "stage_evaluate",
    "integration_check",
    "evidence_export",
    "cleanup_sweep",
    "other",
)

_REGISTRY: CollectorRegistry | None = None
_HTTP_DURATION: Histogram | None = None
_OP_DURATION: Histogram | None = None
_OP_TOTAL: Counter | None = None
_COLLECTOR_AGE: Gauge | None = None
_COLLECTOR_OK: Gauge | None = None
_DROPPED_SPANS: Gauge | None = None
_QUEUE_OLDEST: Gauge | None = None
_OUTBOX_OLDEST: Gauge | None = None
_DISK_FREE_RATIO: Gauge | None = None
_DB_POOL_CHECKED_OUT: Gauge | None = None


def _clamp_label(value: str, allowed: tuple[str, ...]) -> str:
    return value if value in allowed else "other"


def _gauge_or_unknown(value: float | int | None) -> float:
    return float(value) if value is not None else -1.0


def build_metrics_registry() -> CollectorRegistry:
    global _REGISTRY, _HTTP_DURATION, _OP_DURATION, _OP_TOTAL
    global _COLLECTOR_AGE, _COLLECTOR_OK, _DROPPED_SPANS
    global _QUEUE_OLDEST, _OUTBOX_OLDEST, _DISK_FREE_RATIO, _DB_POOL_CHECKED_OUT
    if _REGISTRY is not None:
        return _REGISTRY
    registry = CollectorRegistry()
    # Buckets cover 500ms / 2s targets.
    buckets = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.0, 5.0, 10.0, 30.0)
    _HTTP_DURATION = Histogram(
        "agentforge_http_short_duration_seconds",
        "Short control API request duration (monotonic)",
        ["component", "outcome_class"],
        buckets=buckets,
        registry=registry,
    )
    _OP_DURATION = Histogram(
        "agentforge_operation_duration_seconds",
        "Platform operation duration (monotonic)",
        ["component", "operation_kind", "outcome_class"],
        buckets=buckets,
        registry=registry,
    )
    _OP_TOTAL = Counter(
        "agentforge_operation_total",
        "Operation outcomes",
        ["component", "operation_kind", "outcome_class"],
        registry=registry,
    )
    _COLLECTOR_AGE = Gauge(
        "agentforge_collector_snapshot_age_seconds",
        "Age of last successful collector snapshot",
        registry=registry,
    )
    _COLLECTOR_OK = Gauge(
        "agentforge_collector_last_success",
        "1 if last collector refresh succeeded else 0",
        registry=registry,
    )
    _DROPPED_SPANS = Gauge(
        "agentforge_trace_spans_dropped",
        "Spans dropped by bounded exporter",
        registry=registry,
    )
    _QUEUE_OLDEST = Gauge(
        "agentforge_queue_oldest_wait_seconds",
        "Oldest queue wait from collector snapshot (unknown=-1)",
        registry=registry,
    )
    _OUTBOX_OLDEST = Gauge(
        "agentforge_outbox_oldest_ready_seconds",
        "Oldest outbox ready age from collector snapshot (unknown=-1)",
        registry=registry,
    )
    _DISK_FREE_RATIO = Gauge(
        "agentforge_disk_free_ratio",
        "Free disk ratio for state volume (unknown=-1)",
        registry=registry,
    )
    _DB_POOL_CHECKED_OUT = Gauge(
        "agentforge_db_pool_checked_out",
        "Checked-out DB pool connections from snapshot (unknown=-1)",
        registry=registry,
    )
    _REGISTRY = registry
    return registry


def reset_metrics_registry_for_tests() -> None:
    global _REGISTRY, _HTTP_DURATION, _OP_DURATION, _OP_TOTAL
    global _COLLECTOR_AGE, _COLLECTOR_OK, _DROPPED_SPANS
    global _QUEUE_OLDEST, _OUTBOX_OLDEST, _DISK_FREE_RATIO, _DB_POOL_CHECKED_OUT
    _REGISTRY = None
    _HTTP_DURATION = None
    _OP_DURATION = None
    _OP_TOTAL = None
    _COLLECTOR_AGE = None
    _COLLECTOR_OK = None
    _DROPPED_SPANS = None
    _QUEUE_OLDEST = None
    _OUTBOX_OLDEST = None
    _DISK_FREE_RATIO = None
    _DB_POOL_CHECKED_OUT = None


def observe_operation_duration(
    *,
    component: str,
    operation_kind: str,
    outcome_class: str,
    seconds: float,
) -> None:
    build_metrics_registry()
    assert _OP_DURATION is not None and _OP_TOTAL is not None
    c = _clamp_label(component, COMPONENT_LABELS)
    k = _clamp_label(operation_kind, OPERATION_KIND_LABELS)
    o = _clamp_label(outcome_class, OUTCOME_LABELS)
    _OP_DURATION.labels(c, k, o).observe(max(0.0, seconds))
    _OP_TOTAL.labels(c, k, o).inc()


def observe_http_short(*, outcome_class: str, seconds: float) -> None:
    build_metrics_registry()
    assert _HTTP_DURATION is not None
    o = _clamp_label(outcome_class, OUTCOME_LABELS)
    _HTTP_DURATION.labels("api", o).observe(max(0.0, seconds))


@contextmanager
def track_operation(
    *,
    component: str,
    operation_kind: str,
) -> Iterator[dict[str, str]]:
    state = {"outcome_class": "success"}
    start = time.perf_counter()
    try:
        yield state
    except TimeoutError:
        state["outcome_class"] = "timeout"
        raise
    except Exception:
        state["outcome_class"] = "error"
        raise
    finally:
        observe_operation_duration(
            component=component,
            operation_kind=operation_kind,
            outcome_class=state["outcome_class"],
            seconds=time.perf_counter() - start,
        )


def apply_collector_gauges(snapshot: dict[str, float | int | bool | None]) -> None:
    build_metrics_registry()
    assert _COLLECTOR_AGE is not None and _COLLECTOR_OK is not None
    assert _QUEUE_OLDEST is not None and _OUTBOX_OLDEST is not None
    assert _DISK_FREE_RATIO is not None and _DB_POOL_CHECKED_OUT is not None
    assert _DROPPED_SPANS is not None
    _COLLECTOR_AGE.set(_gauge_or_unknown(snapshot.get("collector_age_seconds")))
    _COLLECTOR_OK.set(1.0 if snapshot.get("collector_ok") else 0.0)
    _QUEUE_OLDEST.set(_gauge_or_unknown(snapshot.get("queue_oldest_wait_seconds")))
    _OUTBOX_OLDEST.set(_gauge_or_unknown(snapshot.get("outbox_oldest_ready_seconds")))
    _DISK_FREE_RATIO.set(_gauge_or_unknown(snapshot.get("disk_free_ratio")))
    _DB_POOL_CHECKED_OUT.set(_gauge_or_unknown(snapshot.get("db_pool_checked_out")))
    dropped = snapshot.get("trace_spans_dropped")
    _DROPPED_SPANS.set(float(dropped) if dropped is not None else 0.0)


def serve_metrics_snapshot() -> bytes:
    """Render current registry only — never run heavy DB/doctor work here."""
    registry = build_metrics_registry()
    return generate_latest(registry)
