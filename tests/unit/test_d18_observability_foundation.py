"""D18-01/02/03/09 stubs: contracts, correlation, redaction, SLI draft goals."""

from __future__ import annotations

import pytest

from agentforge.contracts.common import SCHEMA_VERSION
from agentforge.contracts.observability import (
    REFERENCE_DRAFT_GOAL_SET,
    CoverageReport,
    GoalSet,
    LatencyBoundary,
    validate_measurement_definition,
)
from agentforge.core.config import Settings
from agentforge.observability.context import (
    CorrelationError,
    bind_internal_context,
    clear_correlation,
    current_correlation,
    reset_correlation,
    resolve_correlation_context,
)
from agentforge.observability.redaction import redact_diagnostic_capture, sanitize_log_event
from agentforge.observability.slis import evaluate_goal_set, reference_goal_set


def test_schema_and_revision_for_d18() -> None:
    assert SCHEMA_VERSION == "1.16"
    assert Settings().expected_alembic_revision == "20261115_0030"


def test_reference_goal_set_is_draft_not_passed() -> None:
    goals = reference_goal_set()
    assert goals.approval_status == "draft"
    assert goals.reference_only is True
    assert goals.commit_timestamp_capability == "unverified"
    result = evaluate_goal_set(goals, measurements={})
    assert result["overall"] == "draft_not_evaluable_as_sla"
    assert result["thresholds"]["shortApiP95Seconds"]["passed"] is False
    assert result["thresholds"]["commitToSseEmitP95Seconds"]["status"] == "not_measured"


def test_unverified_commit_boundary_cannot_pass_sse_slo() -> None:
    goals = REFERENCE_DRAFT_GOAL_SET.model_copy(deep=True)
    measured = {
        "sli.created_to_sse_emit_p95": CoverageReport(
            status="implemented",
            measured=True,
            value_kind="proxy",
            sample_count=10,
        )
    }
    result = evaluate_goal_set(goals, measurements=measured)
    assert result["thresholds"]["commitToSseEmitP95Seconds"]["passed"] is False


def test_validate_measurement_rejects_exact_with_unverified_clock() -> None:
    with pytest.raises(ValueError):
        validate_measurement_definition(
            LatencyBoundary(
                metric_id="bad",
                start_event="a",
                end_event="b",
                clock="unverified",
                denominator="all",
                timeout_handling="keep",
                commit_boundary="exact",
            )
        )


def test_draft_goal_set_rejects_confirmed_by() -> None:
    from agentforge.contracts.observability import GoalThresholds

    with pytest.raises(ValueError):
        GoalSet(
            goal_set_version="x",
            approval_status="draft",
            thresholds=GoalThresholds(),
            confirmed_by="user:admin",
        )


def test_correlation_rejects_bad_traceparent_and_baggage() -> None:
    with pytest.raises(CorrelationError):
        resolve_correlation_context(headers={"traceparent": "not-a-trace"})
    with pytest.raises(CorrelationError):
        resolve_correlation_context(headers={"baggage": "authorization=secret-value"})
    ctx = resolve_correlation_context(
        headers={"traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01"}
    )
    assert ctx.trusted is False
    assert ctx.client_traceparent is not None


def test_bind_internal_requires_trusted() -> None:
    from agentforge.contracts.observability import CorrelationContext

    with pytest.raises(CorrelationError):
        bind_internal_context(CorrelationContext(run_id="run_1", trusted=False))
    token = bind_internal_context(CorrelationContext(run_id="run_1", trusted=True))
    assert current_correlation() is not None
    reset_correlation(token)
    clear_correlation()
    assert current_correlation() is None


def test_sanitize_redacts_secrets_and_strips_bodies() -> None:
    cleaned = sanitize_log_event(
        {
            "eventCode": "test",
            "summary": "Authorization: Bearer supersecrettokenvalue",
            "password": "hunter2",
            "request": {"body": "should-not-appear"},
            "prompt": "model prompt",
        }
    )
    assert "supersecrettokenvalue" not in str(cleaned)
    assert cleaned["password"] == "[REDACTED]"
    assert "request" not in cleaned
    assert "prompt" not in cleaned
    assert cleaned["redactionPolicyVersion"]


def test_diagnostic_capture_denied_without_grant() -> None:
    assert redact_diagnostic_capture("secret body", grant_allows_body=False, max_bytes=100) == (
        "[body_capture_denied]"
    )
