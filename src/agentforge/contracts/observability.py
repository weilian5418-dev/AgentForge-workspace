"""Observability / measurement contracts (D18-01)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, field_validator, model_validator

from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText

CoverageStatus = Literal[
    "implemented",
    "integrated",
    "real_environment_verified",
    "not_measured",
    "unknown",
    "unsupported",
    "blocked",
    "n_a",
]

AuthorityKind = Literal["business_fact", "evidence_projection", "runtime_observation"]
MeasurementValueKind = Literal["actual", "estimated", "unknown", "proxy"]
ClockKind = Literal["monotonic", "wall_utc", "db_timestamp", "unverified"]
ApprovalStatus = Literal["draft", "confirmed", "superseded", "rejected"]

OBSERVABILITY_SCHEMA_VERSION: Literal["1"] = "1"
REDACTION_POLICY_VERSION = "redaction-v1"
PROJECTION_VERSION = "evidence-projection-v1"


class CorrelationContext(ContractModel):
    """Trusted correlation fields — never treat client headers as authorization."""

    request_id: OpaqueId | None = None
    trace_id: OpaqueId | None = None
    span_id: OpaqueId | None = None
    parent_span_id: OpaqueId | None = None
    project_id: OpaqueId | None = None
    run_id: OpaqueId | None = None
    plan_version: int | None = Field(default=None, ge=1)
    assignment_version: int | None = Field(default=None, ge=1)
    gate_policy_version: int | None = Field(default=None, ge=1)
    role_id: OpaqueId | None = None
    instance_id: OpaqueId | None = None
    session_binding_id: OpaqueId | None = None
    instance_attempt_id: OpaqueId | None = None
    execution_generation: int | None = Field(default=None, ge=1)
    stage_id: OpaqueId | None = None
    candidate_set_id: OpaqueId | None = None
    candidate_id: OpaqueId | None = None
    release_id: OpaqueId | None = None
    integration_version_id: OpaqueId | None = None
    manifest_id: OpaqueId | None = None
    manifest_hash: Sha256Hex | None = None
    delivery_revision: int | None = Field(default=None, ge=1)
    message_id: OpaqueId | None = None
    delivery_id: OpaqueId | None = None
    protocol_request_id: OpaqueId | None = None
    approval_id: OpaqueId | None = None
    action_digest: Sha256Hex | None = None
    operation_kind: ShortText | None = None
    operation_id: OpaqueId | None = None
    operation_attempt_id: OpaqueId | None = None
    claim_epoch: int | None = Field(default=None, ge=0)
    model_call_id: OpaqueId | None = None
    tool_operation_id: OpaqueId | None = None
    builtin_step_id: OpaqueId | None = None
    evaluation_trial_id: OpaqueId | None = None
    # Untrusted association only — never elevates ACL.
    client_traceparent: ShortText | None = None
    trusted: bool = False


class MeasurementWindow(ContractModel):
    window_id: OpaqueId
    started_at: str
    ended_at: str | None = None
    clock: ClockKind = "wall_utc"
    timezone: str = "UTC"
    warmup_excluded: bool = False
    notes: ShortText | None = None


class LatencyBoundary(ContractModel):
    metric_id: OpaqueId
    start_event: ShortText
    end_event: ShortText
    clock: ClockKind
    denominator: ShortText
    timeout_handling: ShortText
    commit_boundary: Literal["exact", "proxy", "unknown"] = "unknown"
    authority: AuthorityKind = "runtime_observation"


class GoalThresholds(ContractModel):
    short_api_p95_seconds: Decimal | None = None
    commit_to_sse_emit_p95_seconds: Decimal | None = None
    recoverable_crash_detection_seconds: Decimal | None = None
    oldest_queue_alert_seconds: Decimal | None = None
    outbox_delay_alert_seconds: Decimal | None = None
    disk_free_alert_ratio: Decimal | None = None


class EnvironmentRequirement(ContractModel):
    cpu_cores: int | None = Field(default=None, ge=1)
    memory_gb: int | None = Field(default=None, ge=1)
    storage_class: ShortText | None = None
    historical_runs: int | None = Field(default=None, ge=0)
    business_events: int | None = Field(default=None, ge=0)
    role_instances_max: int | None = Field(default=None, ge=1)
    validation_containers_max: int | None = Field(default=None, ge=1)


class GoalSet(ContractModel):
    """Versioned measurement goals. draft ≠ confirmed SLA."""

    goal_set_version: OpaqueId
    approval_status: ApprovalStatus = "draft"
    reference_only: bool = True
    environment_requirement: EnvironmentRequirement | None = None
    thresholds: GoalThresholds
    commit_timestamp_capability: Literal["verified", "unverified", "proxy"] = "unverified"
    confirmed_by: OpaqueId | None = None
    confirmed_at: str | None = None
    schema_version: Literal["1"] = OBSERVABILITY_SCHEMA_VERSION

    @model_validator(mode="after")
    def _draft_cannot_claim_passed(self) -> GoalSet:
        if self.approval_status == "draft" and self.confirmed_by is not None:
            raise ValueError("draft GoalSet cannot carry confirmedBy")
        return self


class CoverageReport(ContractModel):
    status: CoverageStatus
    measured: bool = False
    value_kind: MeasurementValueKind = "unknown"
    detail: ShortText | None = None
    sample_count: int = Field(default=0, ge=0)


REFERENCE_DRAFT_GOAL_SET = GoalSet(
    goal_set_version="reference-draft-v1",
    approval_status="draft",
    reference_only=True,
    environment_requirement=EnvironmentRequirement(
        cpu_cores=8,
        memory_gb=16,
        storage_class="ssd",
        historical_runs=100,
        business_events=100_000,
        role_instances_max=4,
        validation_containers_max=2,
    ),
    thresholds=GoalThresholds(
        short_api_p95_seconds=Decimal("0.5"),
        commit_to_sse_emit_p95_seconds=Decimal("2.0"),
        recoverable_crash_detection_seconds=Decimal("90"),
        oldest_queue_alert_seconds=Decimal("60"),
        outbox_delay_alert_seconds=Decimal("10"),
        disk_free_alert_ratio=Decimal("0.15"),
    ),
    commit_timestamp_capability="unverified",
)


def validate_measurement_definition(defn: LatencyBoundary | dict[str, Any]) -> LatencyBoundary:
    """Strict validation — missing measurement cannot become passed or 0."""
    boundary = defn if isinstance(defn, LatencyBoundary) else LatencyBoundary.model_validate(defn)
    if not boundary.start_event or not boundary.end_event:
        raise ValueError("latency boundary requires start and end events")
    if boundary.clock == "unverified" and boundary.commit_boundary == "exact":
        raise ValueError("unverified clock cannot claim exact commit boundary")
    return boundary


def coverage_cannot_pass_without_measurement(report: CoverageReport) -> None:
    if report.status == "real_environment_verified" and not report.measured:
        raise ValueError("real_environment_verified requires measured=true")
    if report.value_kind == "unknown" and report.sample_count > 0:
        # unknown with samples is allowed only as explicit unknown components
        pass


class LogEventContract(ContractModel):
    event_code: ShortText
    severity: Literal["debug", "info", "warning", "error"]
    component: ShortText
    occurred_at: str
    correlation: CorrelationContext | None = None
    reason_code: ShortText | None = None
    duration_ms: int | None = Field(default=None, ge=0)
    byte_count: int | None = Field(default=None, ge=0)
    count: int | None = Field(default=None, ge=0)
    summary: ShortText | None = None
    redaction_policy_version: str = REDACTION_POLICY_VERSION

    @field_validator("summary")
    @classmethod
    def _summary_bounded(cls, value: str | None) -> str | None:
        if value is not None and len(value) > 512:
            raise ValueError("summary too long")
        return value
