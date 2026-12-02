"""Background-friendly collector snapshot cache (D18-08).

`/metrics` only reads this cache — never runs full-table scans, doctor, or native probes.
"""

from __future__ import annotations

import shutil
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from agentforge.observability.exporters import dropped_span_count
from agentforge.observability.metrics import apply_collector_gauges


@dataclass
class CollectorSnapshot:
    collected_at_monotonic: float
    collector_ok: bool
    queue_oldest_wait_seconds: float | None = None
    outbox_oldest_ready_seconds: float | None = None
    disk_free_ratio: float | None = None
    db_pool_checked_out: float | None = None
    trace_spans_dropped: int = 0
    detail: str | None = None
    unknown_reasons: list[str] = field(default_factory=list)

    def age_seconds(self) -> float:
        return max(0.0, time.perf_counter() - self.collected_at_monotonic)

    def as_gauge_dict(self) -> dict[str, float | int | bool | None]:
        return {
            "collector_age_seconds": self.age_seconds(),
            "collector_ok": self.collector_ok,
            "queue_oldest_wait_seconds": self.queue_oldest_wait_seconds,
            "outbox_oldest_ready_seconds": self.outbox_oldest_ready_seconds,
            "disk_free_ratio": self.disk_free_ratio,
            "db_pool_checked_out": self.db_pool_checked_out,
            "trace_spans_dropped": self.trace_spans_dropped,
        }


_LOCK = threading.Lock()
_SNAPSHOT: CollectorSnapshot | None = None
_MIN_REFRESH_INTERVAL = 5.0
_LAST_REFRESH_ATTEMPT = 0.0


def _disk_free_ratio(path: Path) -> float | None:
    try:
        usage = shutil.disk_usage(path if path.exists() else path.parent)
        if usage.total <= 0:
            return None
        return usage.free / usage.total
    except OSError:
        return None


def refresh_collector_snapshot(
    *,
    state_dir: Path | None = None,
    queue_oldest_wait_seconds: float | None = None,
    outbox_oldest_ready_seconds: float | None = None,
    db_pool_checked_out: float | None = None,
    force: bool = False,
    ok: bool = True,
    detail: str | None = None,
    unknown_reasons: list[str] | None = None,
) -> CollectorSnapshot:
    """Refresh cache. Heavy DB queries must be done by the caller and passed in."""
    global _SNAPSHOT, _LAST_REFRESH_ATTEMPT
    now = time.perf_counter()
    with _LOCK:
        if (
            not force
            and _SNAPSHOT is not None
            and (now - _LAST_REFRESH_ATTEMPT) < _MIN_REFRESH_INTERVAL
        ):
            return _SNAPSHOT
        _LAST_REFRESH_ATTEMPT = now
        disk = _disk_free_ratio(state_dir) if state_dir is not None else None
        unknown = list(unknown_reasons or [])
        if queue_oldest_wait_seconds is None:
            unknown.append("queue_wait_unmeasured")
        if outbox_oldest_ready_seconds is None:
            unknown.append("outbox_ready_unmeasured")
        if db_pool_checked_out is None:
            unknown.append("db_pool_unmeasured")
        if disk is None:
            unknown.append("disk_unmeasured")
        snap = CollectorSnapshot(
            collected_at_monotonic=now,
            collector_ok=ok,
            queue_oldest_wait_seconds=queue_oldest_wait_seconds,
            outbox_oldest_ready_seconds=outbox_oldest_ready_seconds,
            disk_free_ratio=disk,
            db_pool_checked_out=db_pool_checked_out,
            trace_spans_dropped=dropped_span_count(),
            detail=detail,
            unknown_reasons=unknown,
        )
        _SNAPSHOT = snap
        apply_collector_gauges(snap.as_gauge_dict())
        return snap


def get_collector_snapshot() -> CollectorSnapshot | None:
    with _LOCK:
        return _SNAPSHOT


def mark_collector_failed(reason: str) -> CollectorSnapshot:
    """Keep previous values; mark stale/unknown — never zero out on disconnect."""
    global _SNAPSHOT
    with _LOCK:
        prev = _SNAPSHOT
        now = time.perf_counter()
        if prev is None:
            snap = CollectorSnapshot(
                collected_at_monotonic=now,
                collector_ok=False,
                detail=reason,
                unknown_reasons=[reason],
            )
        else:
            snap = CollectorSnapshot(
                collected_at_monotonic=prev.collected_at_monotonic,
                collector_ok=False,
                queue_oldest_wait_seconds=prev.queue_oldest_wait_seconds,
                outbox_oldest_ready_seconds=prev.outbox_oldest_ready_seconds,
                disk_free_ratio=prev.disk_free_ratio,
                db_pool_checked_out=prev.db_pool_checked_out,
                trace_spans_dropped=dropped_span_count(),
                detail=reason,
                unknown_reasons=list(dict.fromkeys([*prev.unknown_reasons, reason])),
            )
        _SNAPSHOT = snap
        apply_collector_gauges(snap.as_gauge_dict())
        return snap


def reset_collector_for_tests() -> None:
    global _SNAPSHOT, _LAST_REFRESH_ATTEMPT
    with _LOCK:
        _SNAPSHOT = None
        _LAST_REFRESH_ATTEMPT = 0.0


def observability_status() -> dict[str, Any]:
    snap = get_collector_snapshot()
    return {
        "collector": None
        if snap is None
        else {
            "ok": snap.collector_ok,
            "ageSeconds": snap.age_seconds(),
            "unknownReasons": snap.unknown_reasons,
            "diskFreeRatio": snap.disk_free_ratio,
            "queueOldestWaitSeconds": snap.queue_oldest_wait_seconds,
            "outboxOldestReadySeconds": snap.outbox_oldest_ready_seconds,
            "detail": snap.detail,
        },
        "traceSpansDropped": dropped_span_count(),
        "note": "metrics endpoint serves cache only; missing samples are unknown not zero",
    }
