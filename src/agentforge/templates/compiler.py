"""Blueprint → PlanSpec compilation against current registries and target facts."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from agentforge.artifacts.validators import ValidatorRegistry, default_registry
from agentforge.contracts.agents import RoleSpec
from agentforge.contracts.artifacts import ArtifactContract, Criterion, ValidatorSpec
from agentforge.contracts.plans import (
    CompilationDiagnostic,
    CompilationReport,
    CompilationStatus,
    IntegrationPolicySpec,
    PlanResourceEstimate,
    PlanSpec,
    PlanStageDefinition,
    PlanWorkPackageSpec,
    RoutingDecision,
)
from agentforge.contracts.stages import StageGatePolicy
from agentforge.contracts.templates import TemplateDocumentV3
from agentforge.integration.checks import CheckError, CheckRegistry
from agentforge.integration.checks import default_registry as check_registry
from agentforge.planning.compiler import CompilerFacts, compile_plan
from agentforge.templates.authorization import TargetContext
from agentforge.templates.bindings import LogicalIdMap, resolve_scope_requests
from agentforge.templates.policies import resolve_policy_requirements


@dataclass(frozen=True, slots=True)
class TemplateCompileResult:
    spec: PlanSpec
    report: CompilationReport
    id_map: LogicalIdMap


def validate_requirements(
    document: TemplateDocumentV3,
    *,
    validators: ValidatorRegistry | None = None,
    checks: CheckRegistry | None = None,
) -> list[CompilationDiagnostic]:
    """Explicit registry/version/config validation — never skip when registry is empty."""
    issues: list[CompilationDiagnostic] = []
    registry = validators or default_registry()
    check_reg = checks or check_registry()
    registered = {(vid, ver) for vid, ver in registry.list_keys()}
    if not registered:
        issues.append(
            CompilationDiagnostic(
                code="validator_registry_empty",
                severity="error",
                message="Validator registry is empty; required validators cannot be satisfied",
            )
        )
    for wp in document.plan.work_packages:
        for deliverable in wp.deliverables:
            for validator in deliverable.validators:
                key = (validator.id, validator.version)
                if key not in registered:
                    issues.append(
                        CompilationDiagnostic(
                            code="validator_unregistered",
                            severity="error",
                            entity_type="validator",
                            entity_id=validator.id,
                            field_path=f"workPackages.{wp.id}.deliverables.{deliverable.id}",
                            message=f"Validator {validator.id}@{validator.version} is not registered",
                        )
                    )
                    continue
                try:
                    validator_adapter = registry.get(validator.id, validator.version)
                    config = dict(validator.config or {})
                    validate_config = getattr(validator_adapter, "validate_config", None)
                    if callable(validate_config):
                        validate_config(config)
                    elif config:
                        issues.append(
                            CompilationDiagnostic(
                                code="validator_config_invalid",
                                severity="error",
                                entity_type="validator",
                                entity_id=validator.id,
                                message=(
                                    f"Validator {validator.id}@{validator.version} "
                                    "does not accept configuration"
                                ),
                            )
                        )
                except Exception as exc:  # noqa: BLE001 — convert to diagnostic
                    issues.append(
                        CompilationDiagnostic(
                            code="validator_config_invalid",
                            severity="error",
                            entity_type="validator",
                            entity_id=validator.id,
                            message=str(exc)[:512],
                        )
                    )
    if document.plan.integration_policy is not None:
        for item in document.plan.integration_policy.checks:
            try:
                check_adapter = check_reg.get(item.check_id, item.check_version)
                check_adapter.validate_config(dict(item.config or {}))
            except CheckError as exc:
                issues.append(
                    CompilationDiagnostic(
                        code=exc.code,
                        severity="error",
                        entity_type="integration_check",
                        entity_id=item.check_id,
                        message=exc.message,
                    )
                )
            except Exception as exc:  # noqa: BLE001
                issues.append(
                    CompilationDiagnostic(
                        code="check_unregistered",
                        severity="error",
                        entity_type="integration_check",
                        entity_id=item.check_id,
                        message=str(exc)[:512],
                    )
                )
    return issues


def resolve_template_blueprint(
    document: TemplateDocumentV3,
    target: TargetContext,
    id_map: LogicalIdMap,
) -> PlanSpec:
    roles = [
        RoleSpec(
            role_id=id_map.roles[role.id],
            responsibilities=role.responsibilities,
            required_capabilities=list(role.required_capabilities),
            read_scopes=resolve_scope_requests(
                list(role.read_scopes), field_path=f"roles.{role.id}.readScopes"
            ),
            write_scopes=resolve_scope_requests(
                list(role.write_scopes), field_path=f"roles.{role.id}.writeScopes"
            ),
            independent_review=role.independent_review,
        )
        for role in document.plan.roles
    ]
    work_packages: list[PlanWorkPackageSpec] = []
    for wp in document.plan.work_packages:
        policy_binding = resolve_policy_requirements(wp.policy_key)
        deliverables = [
            ArtifactContract(
                id=id_map.artifacts[f"{wp.id}:{deliverable.id}"],
                kind=deliverable.kind,
                relative_path=deliverable.relative_path,
                required=deliverable.required,
                criteria=[
                    Criterion(
                        id=criterion.id,
                        description=criterion.description,
                        required=criterion.required,
                    )
                    for criterion in deliverable.criteria
                ],
                validators=[
                    ValidatorSpec(
                        id=validator.id,
                        version=validator.version,
                        criterion_ids=list(validator.criterion_ids),
                        required=validator.required,
                        config=dict(validator.config or {}),
                    )
                    for validator in deliverable.validators
                ],
                independent_review=deliverable.independent_review,
            )
            for deliverable in wp.deliverables
        ]
        work_packages.append(
            PlanWorkPackageSpec(
                id=id_map.work_packages[wp.id],
                stage_id=id_map.stages[wp.stage_id],
                objective=wp.objective,
                owner_role_id=id_map.roles[wp.owner_role_id],
                depends_on=[id_map.work_packages[dep] for dep in wp.depends_on],
                inputs=[],
                deliverables=deliverables,
                read_scopes=resolve_scope_requests(
                    list(wp.read_scopes), field_path=f"workPackages.{wp.id}.readScopes"
                ),
                write_scopes=resolve_scope_requests(
                    list(wp.write_scopes), field_path=f"workPackages.{wp.id}.writeScopes"
                ),
                tool_policy_id=policy_binding.tool_policy_id,
                max_repair_rounds=wp.max_repair_rounds,
            )
        )
    stages = [
        PlanStageDefinition(
            stage_id=id_map.stages[stage.id],
            dependencies=[id_map.stages[dep] for dep in stage.dependencies],
            required_work_packages=[
                id_map.work_packages[wp_id] for wp_id in stage.required_work_packages
            ],
            gate_policy=StageGatePolicy(
                policy=stage.gate_policy.policy,
                version=1,
                required_review_roles=[
                    id_map.roles[role_id] for role_id in stage.gate_policy.required_review_roles
                ],
                require_user_decision=stage.gate_policy.require_user_decision,
                max_repair_rounds=stage.gate_policy.max_repair_rounds,
                conflict_resolution=stage.gate_policy.conflict_resolution,
            ),
        )
        for stage in document.plan.stages
    ]
    integration: IntegrationPolicySpec | None = None
    if document.plan.integration_policy is not None:
        integration_blueprint = document.plan.integration_policy
        integration = IntegrationPolicySpec(
            policy_ref="template-integration-v1",
            checks=[
                {
                    "checkId": item.check_id,
                    "checkVersion": item.check_version,
                    "config": dict(item.config or {}),
                }
                for item in integration_blueprint.checks
            ],
            required_review_roles=[
                id_map.roles[r] for r in integration_blueprint.required_review_roles
            ],
            execution_mode=integration_blueprint.execution_requirement,
        )
    routing_mode = document.defaults.routing_mode
    decided: Literal["single", "team", "needs_input", "undecided"]
    if routing_mode == "auto":
        decided = "undecided"
    elif routing_mode in ("single", "team"):
        decided = routing_mode
    else:
        decided = "undecided"
    estimate = None
    if document.budget_suggestion is not None:
        estimate = PlanResourceEstimate(
            max_tokens=document.budget_suggestion.max_tokens,
            estimated_cost=document.budget_suggestion.max_cost,
            currency=document.budget_suggestion.currency,
            basis="template_budget_suggestion",
        )
    return PlanSpec(
        goal=document.plan.goal,
        constraints=list(document.plan.constraints),
        baseline_id=target.baseline_id,
        input_ids=list(target.input_ids),
        routing=RoutingDecision(
            mode=decided,
            reason="Resolved from template defaults; not an execution authorization",
            rule_version="template-routing-v1",
            model_review_count=0,
        ),
        roles=roles,
        work_packages=work_packages,
        stages=stages,
        gate_policy_version=1,
        resource_estimate=estimate,
        integration_policy=integration,
    )


def compile_template_for_target(
    document: TemplateDocumentV3,
    target: TargetContext,
    id_map: LogicalIdMap,
    *,
    validators: ValidatorRegistry | None = None,
    checks: CheckRegistry | None = None,
) -> TemplateCompileResult:
    req_issues = validate_requirements(document, validators=validators, checks=checks)
    spec = resolve_template_blueprint(document, target, id_map)
    registry = validators or default_registry()
    known = frozenset(registry.list_ids())
    report = compile_plan(spec, CompilerFacts(known_validator_ids=known))
    if req_issues:
        # Required registry failures block even if compile_plan skipped unknown ids.
        merged = list(report.issues) + req_issues
        status: CompilationStatus = report.status
        if any(item.severity == "error" for item in req_issues):
            if any(i.code.endswith("invalid") or "config" in i.code for i in req_issues):
                status = "invalid"
            else:
                status = "blocked"
        report = CompilationReport(
            status=status,
            compiler_version=report.compiler_version,
            issues=merged,
            warnings=list(report.warnings),
            capability_evidence_refs=list(report.capability_evidence_refs),
        )
    return TemplateCompileResult(spec=spec, report=report, id_map=id_map)


@dataclass(frozen=True, slots=True)
class TrustedTemplateProposal:
    """Internal-only proposal payload for PlanningService.propose_from_template."""

    spec: PlanSpec
    template_version_id: str
    template_content_hash: str
    preview_hash: str | None
    summary: str
    source_metadata: dict[str, Any]
