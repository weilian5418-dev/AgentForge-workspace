"""D18-07～10: trace, metrics, SLI, alerts, resource admission."""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from typer.testing import CliRunner

from agentforge.capacity.admission import evaluate_resource_admission
from agentforge.cli.main import app
from agentforge.core.config import Settings
from agentforge.observability.alerts import (
    evaluate_alert_rules,
    reset_alerts_for_tests,
)
from agentforge.observability.collectors import (
    mark_collector_failed,
    refresh_collector_snapshot,
    reset_collector_for_tests,
)
from agentforge.observability.exporters import (
    build_trace_export_policy,
    record_span_drop,
    reset_export_stats_for_tests,
)
from agentforge.observability.metrics import (
    build_metrics_registry,
    observe_operation_duration,
    reset_metrics_registry_for_tests,
    serve_metrics_snapshot,
)
from agentforge.observability.propagation import extract_trace_association, inject_traceparent
from agentforge.observability.slis import (
    measure_delivery_latency,
    measure_event_emit_delay,
    measure_stop_latency,
)
from agentforge.observability.tracing import (
    link_async_operation,
    memory_span_snapshot,
    reset_memory_spans_for_tests,
    start_operation_span,
)


@pytest.fixture(autouse=True)
def _reset_observability() -> None:
    reset_memory_spans_for_tests()
    reset_export_stats_for_tests()
    reset_metrics_registry_for_tests()
    reset_collector_for_tests()
    reset_alerts_for_tests()
    yield
    reset_memory_spans_for_tests()
    reset_export_stats_for_tests()
    reset_metrics_registry_for_tests()
    reset_collector_for_tests()
    reset_alerts_for_tests()


def test_short_spans_and_async_link() -> None:
    build_trace_export_policy(mode="memory")
    with start_operation_span(
        "api.request",
        component="api",
        operation_kind="http_short",
        attributes={"af.outcome_class": "success", "prompt": "SECRET"},
    ) as span:
        ctx = span.get_span_context()
        trace_id = format(ctx.trace_id, "032x")
        span_id = format(ctx.span_id, "016x")
    child = link_async_operation(
        parent_trace_id=trace_id,
        parent_span_id=span_id,
        name="queue.claim",
        component="queue",
        operation_kind="queue_claim",
    )
    child.end()
    snaps = memory_span_snapshot()
    assert any(s["name"] == "api.request" for s in snaps)
    # prompt must not appear in exported attributes
    for s in snaps:
        assert "prompt" not in s["attributes"]
        assert "SECRET" not in str(s)


def test_trace_drop_and_propagation() -> None:
    record_span_drop("queue_full")
    headers = inject_traceparent(trace_id="0" * 32, span_id="b" * 16)
    assoc = extract_trace_association(headers)
    assert "traceparent" in assoc
    from agentforge.observability.context import CorrelationError

    with pytest.raises(CorrelationError):
        extract_trace_association({"baggage": "password=nope"})


def test_metrics_finite_labels_and_no_run_id_series() -> None:
    build_metrics_registry()
    # Many distinct "run ids" must clamp to other / not create unbounded labels
    for i in range(100):
        observe_operation_duration(
            component="api",
            operation_kind=f"run_{i}",  # not in enum → other
            outcome_class="success",
            seconds=0.01,
        )
    text = serve_metrics_snapshot().decode("utf-8")
    assert "agentforge_operation_total" in text
    assert 'operation_kind="other"' in text
    assert "run_99" not in text


def test_collector_stale_not_zeroed(tmp_path: Path) -> None:
    snap = refresh_collector_snapshot(
        state_dir=tmp_path,
        queue_oldest_wait_seconds=12.0,
        outbox_oldest_ready_seconds=3.0,
        db_pool_checked_out=2,
        force=True,
        ok=True,
    )
    assert snap.queue_oldest_wait_seconds == 12.0
    failed = mark_collector_failed("db_disconnect")
    assert failed.collector_ok is False
    assert failed.queue_oldest_wait_seconds == 12.0  # not cleared to 0


def test_sli_keeps_failures_and_proxy_sse() -> None:
    delivery = measure_delivery_latency(
        [0.1, 0.2, 0.4, 0.5, 1.0],
        ["success", "success", "success", "error", "timeout"],
    )
    assert delivery["successCount"] == 3
    assert delivery["errorCount"] == 1
    assert delivery["timeoutCount"] == 1
    assert delivery["p95Seconds"] is not None

    emit = measure_event_emit_delay([0.5, 1.0], ["success", "success"])
    assert emit["sloClaimAllowed"] is False
    assert emit["valueKind"] == "proxy"

    stop = measure_stop_latency([2.0], ["censored"])
    assert stop["censoredCount"] == 1
    assert stop["p95Seconds"] is None


def test_alert_unknown_on_missing_and_for_duration(tmp_path: Path) -> None:
    refresh_collector_snapshot(state_dir=tmp_path, force=True, ok=True)
    # disk may be measured; queue/outbox unknown → unknown state
    results = evaluate_alert_rules()
    by_rule = {r["ruleId"]: r for r in results}
    assert by_rule["oldest_queue_wait"]["state"] == "unknown"
    assert by_rule["outbox_delay"]["state"] == "unknown"

    refresh_collector_snapshot(
        state_dir=tmp_path,
        queue_oldest_wait_seconds=120.0,
        outbox_oldest_ready_seconds=1.0,
        force=True,
        ok=True,
    )
    t0 = time.perf_counter()
    pending = evaluate_alert_rules(now=t0)
    assert any(r["ruleId"] == "oldest_queue_wait" and r["state"] == "pending" for r in pending)
    firing = evaluate_alert_rules(now=t0 + 60)
    assert any(r["ruleId"] == "oldest_queue_wait" and r["state"] == "firing" for r in firing)


def test_resource_admission_rejects_low_disk_keeps_stop(tmp_path: Path) -> None:
    settings = Settings(state_dir=tmp_path)
    # Simulate low disk via snapshot override path: mark failed then inject values
    refresh_collector_snapshot(
        state_dir=tmp_path,
        queue_oldest_wait_seconds=1.0,
        outbox_oldest_ready_seconds=1.0,
        db_pool_checked_out=1,
        force=True,
        ok=True,
    )
    from agentforge.observability import collectors

    snap = collectors.get_collector_snapshot()
    assert snap is not None
    snap.disk_free_ratio = 0.05

    new_work = evaluate_resource_admission(settings, intent="new_work")
    assert new_work.decision == "reject"
    assert new_work.allows_stop_cancel is True
    stop = evaluate_resource_admission(settings, intent="stop_cancel")
    assert stop.decision == "control_only"
    assert stop.allows_stop_cancel is True


def test_observability_cli_status() -> None:
    runner = CliRunner()
    result = runner.invoke(app, ["observability", "status", "--json"])
    assert result.exit_code == 0, result.output
    assert "goalSetVersion" in result.output or "reference-draft-v1" in result.output
