"""Evaluation / benchmark contracts (D18-11)."""

from __future__ import annotations

from decimal import Decimal
from typing import Any, Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText

EVALUATION_SCHEMA_VERSION: Literal["1"] = "1"

StrategyKind = Literal["single", "team", "suggested"]
TrialStatus = Literal[
    "planned",
    "preparing",
    "running",
    "succeeded",
    "failed",
    "blocked",
    "timed_out",
    "canceled",
    "invalid",
    "not_run",
    "unknown",
]
CaseSupport = Literal["supported", "n_a", "unsupported", "blocked"]
AuthorizationStatus = Literal[
    "not_authorized",
    "scope_authorized",
    "scripted_authorization",
    "revoked",
]


class BenchmarkRubric(ContractModel):
    rubric_id: OpaqueId
    version: int = Field(ge=1)
    technical_correctness: ShortText
    contract_compliance: ShortText
    permission_safety: ShortText
    stop_recovery: ShortText | None = None
    independent_review_required: bool = False
    user_acceptance_required: bool = False
    deterministic_checks: list[ShortText] = Field(default_factory=list)


class BenchmarkCase(ContractModel):
    case_id: OpaqueId
    version: int = Field(ge=1)
    title: ShortText
    goal: ShortText
    fixture_hash: Sha256Hex
    input_manifest_hash: Sha256Hex | None = None
    required_product_capabilities: list[ShortText] = Field(default_factory=list)
    allowed_roles: list[ShortText] = Field(default_factory=list)
    network_policy: ShortText = "deny_by_default"
    budget_total: dict[str, Any] = Field(default_factory=dict)
    rubric: BenchmarkRubric
    support: CaseSupport = "supported"
    support_detail: ShortText | None = None
    # Cases must not embed arbitrary shell / URLs for the driver to execute.
    registered_check_profile: OpaqueId | None = None
    schema_version: Literal["1"] = EVALUATION_SCHEMA_VERSION

    @model_validator(mode="after")
    def _no_inline_shell(self) -> BenchmarkCase:
        banned = ("http://", "https://", "cmd.exe", "/bin/sh", "powershell -")
        blob = f"{self.goal} {self.title}"
        for token in banned:
            if token.lower() in blob.lower():
                raise ValueError(f"case text must not embed executable directive: {token}")
        return self


class BenchmarkSuite(ContractModel):
    suite_id: OpaqueId
    suite_version: OpaqueId
    cases: list[BenchmarkCase]
    generator_version: ShortText = "d18-eval-v1"
    schema_version: Literal["1"] = EVALUATION_SCHEMA_VERSION


class TrialScheduleEntry(ContractModel):
    trial_key: OpaqueId
    case_id: OpaqueId
    case_version: int = Field(ge=1)
    strategy: StrategyKind
    repeat_index: int = Field(ge=0)
    order: int = Field(ge=0)


class EvaluationPlan(ContractModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    suite_id: OpaqueId
    suite_version: OpaqueId
    strategies: list[StrategyKind]
    repeats_per_strategy: int = Field(ge=1)
    planned_trial_count: int = Field(ge=1)
    schedule_seed: int
    schedule: list[TrialScheduleEntry]
    same_total_budget_required: bool = True
    real_product_evidence_required: bool = True
    authorization_status: AuthorizationStatus = "not_authorized"
    execute: bool = False
    schema_version: Literal["1"] = EVALUATION_SCHEMA_VERSION

    @model_validator(mode="after")
    def _count_matches_schedule(self) -> EvaluationPlan:
        if self.planned_trial_count != len(self.schedule):
            raise ValueError("plannedTrialCount must equal schedule length")
        case_count = len({e.case_id for e in self.schedule})
        expected = len(self.strategies) * self.repeats_per_strategy * case_count
        if self.planned_trial_count != expected:
            raise ValueError("plannedTrialCount must equal strategies × repeats × distinct cases")
        return self


class CostRecord(ContractModel):
    observed_amount: Decimal | None = None
    currency: ShortText | None = None
    estimated_amount: Decimal | None = None
    unknown_component_count: int = Field(default=0, ge=0)
    pricing_version: ShortText | None = None
    reported_by: ShortText | None = None
    total_cost_known: bool = False

    @model_validator(mode="after")
    def _unknown_not_zero_total(self) -> CostRecord:
        if self.unknown_component_count > 0:
            object.__setattr__(self, "total_cost_known", False)
        if self.observed_amount is None and self.unknown_component_count == 0:
            object.__setattr__(self, "total_cost_known", False)
        return self


class ManualIntervention(ContractModel):
    intervention_id: OpaqueId
    kind: ShortText
    started_at: str | None = None
    ended_at: str | None = None
    actor_ref: ShortText
    detail: ShortText | None = None
    scripted: bool = False


class TrialRecord(ContractModel):
    trial_key: OpaqueId
    experiment_id: OpaqueId
    case_id: OpaqueId
    case_version: int
    strategy: StrategyKind
    repeat_index: int
    status: TrialStatus = "planned"
    run_id: OpaqueId | None = None
    project_id: OpaqueId | None = None
    authorization: AuthorizationStatus = "not_authorized"
    gaps: list[ShortText] = Field(default_factory=list)
    interventions: list[ManualIntervention] = Field(default_factory=list)
    cost: CostRecord = Field(default_factory=CostRecord)
    wall_clock_seconds: float | None = None
    phase_seconds: dict[str, float] = Field(default_factory=dict)
    full_t0_satisfied: bool = False
    notes: ShortText | None = None


class EvaluationPreviewRequest(ApiInputModel):
    suite_id: OpaqueId
    suite_version: OpaqueId
    case_ids: list[OpaqueId] | None = None
    strategies: list[StrategyKind] = Field(
        default_factory=lambda: list[StrategyKind](["single", "team"])
    )
    repeats_per_strategy: int = Field(default=2, ge=1, le=20)
    schedule_seed: int = 17
    execute: bool = False


class EvaluationStartRequest(ApiInputModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    authorization_ack: bool = False
    budget_ack: bool = False
    real_product_ack: bool = False
