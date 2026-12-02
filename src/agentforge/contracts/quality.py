"""QA release-gate contracts (D20-01～07)."""

from __future__ import annotations

from typing import Any, Literal

from pydantic import Field, model_validator

from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, Sha256Hex, ShortText
from agentforge.contracts.operations import CompatibilityVector

QUALITY_SCHEMA_VERSION: Literal["1"] = "1"

EvidenceLevel = Literal[
    "unit_mechanism",
    "real_database",
    "real_files_git",
    "protocol_fixture",
    "deployed_fixture",
    "real_product",
    "real_target_service",
    "isolated_install_restore",
    "real_capacity",
]

CaseOutcome = Literal[
    "passed",
    "failed",
    "blocked",
    "not_run",
    "skipped",
    "xfail",
    "xpass",
    "unknown",
    "stale",
    "invalid",
    "n_a",
]

GateDecision = Literal[
    "passed",
    "needs_fix",
    "needs_verification",
    "optional_n_a",
]

RequirementKind = Literal["FR", "BE", "OPS", "F", "R"]


class RequirementSpec(ContractModel):
    requirement_id: OpaqueId
    kind: RequirementKind
    title: ShortText
    required: bool = True
    optional_when_disabled: bool = False
    min_evidence_level: EvidenceLevel
    notes: ShortText | None = None
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION


class ScopeDecision(ContractModel):
    decision_id: OpaqueId
    requirement_id: OpaqueId
    action: Literal["exclude_optional", "limit_support_combo", "keep_required"]
    approver_ref: ShortText
    reason: ShortText
    new_scope_hash: Sha256Hex | None = None


class ReleaseScope(ContractModel):
    scope_id: OpaqueId
    scope_hash: Sha256Hex
    baseline_hash: Sha256Hex
    requirement_ids: list[OpaqueId]
    enabled_optional: list[OpaqueId] = Field(default_factory=list)
    disabled_optional: list[OpaqueId] = Field(default_factory=list)
    support_combos: list[ShortText] = Field(default_factory=list)
    decisions: list[ScopeDecision] = Field(default_factory=list)
    known_limitations: list[ShortText] = Field(default_factory=list)
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION


class CandidateFingerprint(ContractModel):
    candidate_id: OpaqueId
    fingerprint_hash: Sha256Hex
    source_commit: ShortText | None = None
    source_dirty: bool = False
    source_archive_hash: Sha256Hex | None = None
    wheel_sha256: Sha256Hex | None = None
    lockfile_hash: Sha256Hex | None = None
    schema_set_hash: Sha256Hex | None = None
    compatibility: CompatibilityVector | None = None
    scope_hash: Sha256Hex
    policy_version: ShortText
    product_evidence: dict[str, str] = Field(default_factory=dict)
    suite_hash: Sha256Hex | None = None
    frozen_at: str
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION

    @model_validator(mode="after")
    def _dirty_requires_archive(self) -> CandidateFingerprint:
        if self.source_dirty and self.source_archive_hash is None:
            raise ValueError("dirty source requires sourceArchiveHash")
        return self


class EvidenceRecord(ContractModel):
    evidence_id: OpaqueId
    requirement_id: OpaqueId
    test_case_id: OpaqueId
    candidate_id: OpaqueId
    scope_hash: Sha256Hex
    policy_version: ShortText
    evidence_level: EvidenceLevel
    outcome: CaseOutcome
    measured_at: str
    object_hash: Sha256Hex | None = None
    trial_id: OpaqueId | None = None
    run_id: OpaqueId | None = None
    human_steps: list[ShortText] = Field(default_factory=list)
    stale_reason: ShortText | None = None
    invalid_reason: ShortText | None = None
    body_claims: dict[str, Any] = Field(default_factory=dict)
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION


class CaseResultView(ContractModel):
    test_case_id: OpaqueId
    requirement_id: OpaqueId
    outcome: CaseOutcome
    evidence_level: EvidenceLevel
    candidate_id: OpaqueId
    satisfies_real_product_predicate: bool = False
    reason: ShortText | None = None


class OpenDefect(ContractModel):
    defect_id: OpaqueId
    severity: Literal["hard_blocker", "p1", "p2", "known_issue"]
    category: ShortText
    title: ShortText
    closed: bool = False


class VerifiedEvidenceSet(ContractModel):
    set_hash: Sha256Hex
    candidate_id: OpaqueId
    scope_hash: Sha256Hex
    policy_version: ShortText
    results: list[CaseResultView]
    defects: list[OpenDefect] = Field(default_factory=list)
    reused_evidence_ids: list[OpaqueId] = Field(default_factory=list)
    stale_evidence_ids: list[OpaqueId] = Field(default_factory=list)
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION


class GateFinding(ContractModel):
    code: ShortText
    severity: Literal["blocker", "gap", "info"]
    detail: ShortText
    requirement_id: OpaqueId | None = None


class ReleaseGateEvaluation(ContractModel):
    evaluation_id: OpaqueId
    decision: GateDecision
    candidate_id: OpaqueId
    scope_hash: Sha256Hex
    evidence_set_hash: Sha256Hex
    findings: list[GateFinding] = Field(default_factory=list)
    release_eligible: bool = False
    published: bool = False
    actual_release_decision_recorded: bool = False
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION

    @model_validator(mode="after")
    def _no_auto_publish(self) -> ReleaseGateEvaluation:
        if self.published and not self.actual_release_decision_recorded:
            raise ValueError("published requires separate actual release decision record")
        if self.release_eligible and self.decision != "passed":
            raise ValueError("releaseEligible only when decision=passed")
        return self


class CampaignPlan(ContractModel):
    plan_id: OpaqueId
    plan_hash: Sha256Hex
    candidate_id: OpaqueId
    scope_id: OpaqueId
    policy_version: ShortText
    execute: bool = False
    authorization_status: Literal["not_authorized", "authorized", "blocked", "expired"] = (
        "not_authorized"
    )
    lane_policy: dict[str, str] = Field(default_factory=dict)
    schema_version: Literal["1"] = QUALITY_SCHEMA_VERSION


class CampaignPlanRequest(ApiInputModel):
    candidate_id: OpaqueId
    scope_id: OpaqueId
    execute: bool = False
    authorize: bool = False
