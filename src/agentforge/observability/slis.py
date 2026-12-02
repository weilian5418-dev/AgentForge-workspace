"""SLI definitions, sample measurements, draft goal evaluation (D18-01 / D18-09)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any, Literal

from agentforge.contracts.observability import (
    REFERENCE_DRAFT_GOAL_SET,
    CoverageReport,
    GoalSet,
    LatencyBoundary,
    validate_measurement_definition,
)

SHORT_API_LATENCY = LatencyBoundary(
    metric_id="sli.short_api_p95",
    start_event="http.request.received",
    end_event="http.response.completed",
    clock="monotonic",
    denominator="successful_and_failed_short_control_requests",
    timeout_handling="count_timeout_separately_do_not_omit",
    commit_boundary="exact",
    authority="runtime_observation",
)

# Event.createdAt is pre-commit — only a proxy until after-commit instrumentation exists.
EVENT_EMIT_LATENCY = LatencyBoundary(
    metric_id="sli.created_to_sse_emit_p95",
    start_event="event.created_at",
    end_event="sse.emit",
    clock="wall_utc",
    denominator="emitted_events_in_window",
    timeout_handling="retain_censored_samples",
    commit_boundary="proxy",
    authority="runtime_observation",
)

STOP_LATENCY = LatencyBoundary(
    metric_id="sli.stop_request_to_proof",
    start_event="stop.request",
    end_event="stop.proof",
    clock="db_timestamp",
    denominator="stop_requests_including_timeout",
    timeout_handling="pending_age_separate_series",
    commit_boundary="exact",
    authority="business_fact",
)

SampleOutcome = Literal["success", "error", "timeout", "canceled", "censored"]


def reference_goal_set() -> GoalSet:
    return REFERENCE_DRAFT_GOAL_SET.model_copy(deep=True)


def _percentile(sorted_values: Sequence[float], p: float) -> float | None:
    if not sorted_values:
        return None
    if len(sorted_values) == 1:
        return sorted_values[0]
    rank = (len(sorted_values) - 1) * p
    lo = int(rank)
    hi = min(lo + 1, len(sorted_values) - 1)
    frac = rank - lo
    return sorted_values[lo] * (1 - frac) + sorted_values[hi] * frac


def _summarize_samples(
    *,
    metric_id: str,
    boundary: LatencyBoundary,
    samples_seconds: Sequence[float],
    outcomes: Sequence[SampleOutcome],
) -> dict[str, Any]:
    if len(samples_seconds) != len(outcomes):
        raise ValueError("samples and outcomes length mismatch")
    success = [s for s, o in zip(samples_seconds, outcomes, strict=True) if o == "success"]
    errors = sum(1 for o in outcomes if o == "error")
    timeouts = sum(1 for o in outcomes if o == "timeout")
    censored = sum(1 for o in outcomes if o == "censored")
    canceled = sum(1 for o in outcomes if o == "canceled")
    ordered = sorted(success)
    p95 = _percentile(ordered, 0.95)
    return {
        "metricId": metric_id,
        "boundary": boundary.model_dump(mode="json", by_alias=True),
        "sampleCount": len(samples_seconds),
        "successCount": len(success),
        "errorCount": errors,
        "timeoutCount": timeouts,
        "canceledCount": canceled,
        "censoredCount": censored,
        "p95Seconds": p95,
        "method": "raw_sample_quantile" if ordered else "not_measured",
        "note": (
            "p95 over success samples only; errors/timeouts/censored reported separately — "
            "success-only p95 must not hide failures"
        ),
        "measured": len(samples_seconds) > 0,
        "commitBoundary": boundary.commit_boundary,
    }


def measure_delivery_latency(
    samples_seconds: Sequence[float],
    outcomes: Sequence[SampleOutcome],
) -> dict[str, Any]:
    validate_measurement_definition(SHORT_API_LATENCY)
    return _summarize_samples(
        metric_id=SHORT_API_LATENCY.metric_id,
        boundary=SHORT_API_LATENCY,
        samples_seconds=samples_seconds,
        outcomes=outcomes,
    )


def measure_stop_latency(
    samples_seconds: Sequence[float],
    outcomes: Sequence[SampleOutcome],
) -> dict[str, Any]:
    validate_measurement_definition(STOP_LATENCY)
    return _summarize_samples(
        metric_id=STOP_LATENCY.metric_id,
        boundary=STOP_LATENCY,
        samples_seconds=samples_seconds,
        outcomes=outcomes,
    )


def measure_event_emit_delay(
    samples_seconds: Sequence[float],
    outcomes: Sequence[SampleOutcome],
    *,
    commit_boundary_verified: bool = False,
) -> dict[str, Any]:
    """Uses Event.createdAt→emit as proxy unless commit boundary is verified."""
    validate_measurement_definition(EVENT_EMIT_LATENCY)
    summary = _summarize_samples(
        metric_id=EVENT_EMIT_LATENCY.metric_id,
        boundary=EVENT_EMIT_LATENCY,
        samples_seconds=samples_seconds,
        outcomes=outcomes,
    )
    if not commit_boundary_verified:
        summary["sloClaimAllowed"] = False
        summary["detail"] = (
            "created_to_emit is proxy for commit_to_emit; cannot claim original commit→SSE SLO"
        )
        summary["valueKind"] = "proxy"
    else:
        summary["sloClaimAllowed"] = True
        summary["valueKind"] = "actual"
    return summary


def evaluate_goal_set(
    goal_set: GoalSet,
    *,
    measurements: dict[str, CoverageReport],
) -> dict[str, Any]:
    """Never mark draft goals as passed when measurement is missing."""
    validate_measurement_definition(SHORT_API_LATENCY)
    validate_measurement_definition(EVENT_EMIT_LATENCY)
    results: dict[str, Any] = {
        "goalSetVersion": goal_set.goal_set_version,
        "approvalStatus": goal_set.approval_status,
        "referenceOnly": goal_set.reference_only,
        "commitTimestampCapability": goal_set.commit_timestamp_capability,
        "thresholds": {},
    }
    mapping = {
        "shortApiP95Seconds": "sli.short_api_p95",
        "commitToSseEmitP95Seconds": "sli.created_to_sse_emit_p95",
        "recoverableCrashDetectionSeconds": "sli.crash_detection",
    }
    for label, metric_id in mapping.items():
        report = measurements.get(metric_id)
        if report is None or not report.measured:
            results["thresholds"][label] = {
                "status": "not_measured",
                "passed": False,
                "detail": "missing measurement — not counted as 0 or pass",
            }
            continue
        if (
            metric_id == "sli.created_to_sse_emit_p95"
            and goal_set.commit_timestamp_capability != "verified"
        ):
            results["thresholds"][label] = {
                "status": "proxy_or_unverified",
                "passed": False,
                "detail": "commit boundary not verified; cannot claim original SLO",
            }
            continue
        results["thresholds"][label] = {
            "status": report.status,
            "passed": False,
            "sampleCount": report.sample_count,
            "valueKind": report.value_kind,
        }
    if goal_set.approval_status == "draft":
        results["overall"] = "draft_not_evaluable_as_sla"
    else:
        results["overall"] = "evaluated_without_auto_pass"
    return results
