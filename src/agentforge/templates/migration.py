"""Explicit v1/v2 → v3 migration proposals (never silently executable)."""

from __future__ import annotations

from typing import Any

from agentforge.contracts.templates import TemplateDocument, TemplateDocumentV1Legacy
from agentforge.templates.contracts import (
    MigrationGap,
    MigrationProposal,
    TemplateYamlError,
    detect_template_version,
)

MIGRATOR_VERSION = "template-migrator-v1"


def propose_v1_migration(raw_mapping: dict[str, Any]) -> MigrationProposal:
    version = detect_template_version(raw_mapping)
    if version != "1":
        raise TemplateYamlError(
            "migration_version", "propose_v1_migration requires schemaVersion 1"
        )
    # Validate readable legacy shape without treating open work_packages as portable v3.
    legacy = TemplateDocumentV1Legacy.model_validate(raw_mapping)
    gaps: list[MigrationGap] = [
        MigrationGap(
            field_path="plan.roles",
            reason_code="roles_required",
            message="v1 templates have no typed roles; declare roles and requiredCapabilities.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="plan.stages",
            reason_code="stages_required",
            message="v1 templates have no stage gates; declare stages and gate policies.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="plan.workPackages",
            reason_code="artifact_contracts_required",
            message="v1 work packages must be rewritten with full artifact contracts and validators.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="inputSlots",
            reason_code="input_slots_required",
            message="Declare portable inputSlots; do not carry runtime artifact/source IDs.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="assignmentsRequired",
            reason_code="assignment_semantics_changed",
            message="Role assignment is always required for new runs; legacy flags are not preserved.",
            user_decision_required=True,
        ),
    ]
    parameters: dict[str, Any] = {
        key: {
            "type": spec.type,
            "required": spec.required,
            "description": spec.description,
        }
        for key, spec in legacy.parameters.items()
    }
    proposed: dict[str, Any] = {
        "kind": "template_migration_proposal_v1",
        "schemaVersion": "3",
        "name": legacy.name,
        "description": "Migrated from schemaVersion 1 — fill gaps before import.",
        "parameters": parameters,
        "inputSlots": {},
        "defaults": {
            "routingMode": legacy.routing_mode,
            "executionRequirement": legacy.execution_profile,
            "failurePolicy": legacy.failure_policy,
            "maxRepairRounds": legacy.max_repair_rounds,
        },
        "plan": {
            "goal": "{{task_goal}}",
            "constraints": [],
            "roles": [],
            "workPackages": [],
            "stages": [],
        },
        "provenance": {
            "kind": "migrated",
            "claimedOutcome": "unknown",
            "note": "v1 migration proposal — not an executable template.",
        },
        "sourceWorkPackages": legacy.work_packages,
    }
    if "task_goal" not in parameters:
        parameters["task_goal"] = {
            "type": "string",
            "required": True,
            "maxLength": 512,
            "description": "Task goal for the new run",
        }
        gaps.append(
            MigrationGap(
                field_path="parameters.task_goal",
                reason_code="goal_parameter_added",
                message="Added required task_goal parameter; confirm wording before import.",
                user_decision_required=True,
            )
        )
    return MigrationProposal(
        source_schema_version="1",
        migrator_version=MIGRATOR_VERSION,
        proposed_document=proposed,
        gaps=gaps,
        notes=[
            "Do not import this proposal as v3 until gaps are resolved.",
            "Runtime IDs, sessions, grants, and approvals must not be carried forward.",
        ],
    )


def propose_v2_migration(raw_mapping: dict[str, Any]) -> MigrationProposal:
    version = detect_template_version(raw_mapping)
    if version != "2":
        raise TemplateYamlError(
            "migration_version", "propose_v2_migration requires schemaVersion 2"
        )
    doc = TemplateDocument.model_validate(raw_mapping)
    gaps: list[MigrationGap] = [
        MigrationGap(
            field_path="plan.workPackages.deliverables",
            reason_code="artifact_contracts_required",
            message="v2 outputKinds cannot become validators; supply full artifact contracts.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="inputSlots",
            reason_code="input_slots_required",
            message="Declare portable inputSlots for required inputs.",
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="assignmentsRequired",
            reason_code="assignment_semantics_changed",
            message=(
                "assignmentsRequired=false is not preserved; new runs always require "
                "fresh role assignment and plan confirmation."
            ),
            user_decision_required=True,
        ),
        MigrationGap(
            field_path="budgetSuggestion",
            reason_code="budget_optional",
            message="Optionally add a typed budgetSuggestion with decimal maxCost strings.",
            user_decision_required=False,
        ),
    ]
    roles = [
        {
            "id": role.id,
            "responsibilities": role.responsibilities or f"Role {role.id}",
            "requiredCapabilities": list(role.required_capabilities),
            "readScopes": list(role.read_scopes),
            "writeScopes": list(role.write_scopes),
            "independentReview": role.independent_review,
        }
        for role in doc.roles
    ]
    stages = [
        {
            "id": stage.id,
            "dependencies": list(stage.depends_on),
            "requiredWorkPackages": [wp.id for wp in doc.work_packages if wp.stage_id == stage.id],
            "gatePolicy": {
                "policy": stage.gate_policy,
                "requiredReviewRoles": list(stage.required_review_roles),
                "requireUserDecision": True,
                "maxRepairRounds": stage.max_repair_rounds,
                "conflictResolution": "escalate_user",
            },
        }
        for stage in doc.stages
    ]
    work_packages = [
        {
            "id": wp.id,
            "stageId": wp.stage_id,
            "ownerRoleId": wp.owner_role_id,
            "objective": wp.objective,
            "dependsOn": list(wp.depends_on),
            "inputSlots": [],
            "readScopes": [],
            "writeScopes": [],
            "policyKey": "restricted",
            "maxRepairRounds": doc.max_repair_rounds,
            "deliverables": [],
            "legacyOutputKinds": list(wp.output_kinds),
        }
        for wp in doc.work_packages
    ]
    parameters_v2: dict[str, Any] = {
        key: {
            "type": spec.type,
            "required": spec.required,
            "description": spec.description,
        }
        for key, spec in doc.parameters.items()
    }
    proposed = {
        "kind": "template_migration_proposal_v1",
        "schemaVersion": "3",
        "name": doc.name,
        "description": "Migrated from schemaVersion 2 — complete deliverables before import.",
        "parameters": parameters_v2,
        "inputSlots": {},
        "defaults": {
            "routingMode": doc.routing_mode,
            "executionRequirement": doc.execution_profile,
            "failurePolicy": doc.failure_policy,
            "maxRepairRounds": doc.max_repair_rounds,
        },
        "plan": {
            "goal": "{{task_goal}}",
            "constraints": [],
            "roles": roles,
            "workPackages": work_packages,
            "stages": stages,
        },
        "provenance": {
            "kind": "migrated",
            "claimedOutcome": "unknown",
            "note": "v2 migration proposal — not an executable template.",
        },
        "legacyAssignmentsRequired": doc.assignments_required,
    }
    if "task_goal" not in parameters_v2:
        parameters_v2["task_goal"] = {
            "type": "string",
            "required": True,
            "maxLength": 512,
            "description": "Task goal for the new run",
        }
    if not doc.assignments_required:
        gaps.append(
            MigrationGap(
                field_path="legacyAssignmentsRequired",
                reason_code="assignment_forced",
                message="Source set assignmentsRequired=false; v3 always requires assignment.",
                user_decision_required=True,
            )
        )
    return MigrationProposal(
        source_schema_version="2",
        migrator_version=MIGRATOR_VERSION,
        proposed_document=proposed,
        gaps=gaps,
        notes=[
            "Fill deliverables/validators before calling v3 import.",
            "Do not copy session, profile, grant, or approval identities.",
        ],
    )


def validate_migration_result(proposal: MigrationProposal) -> list[MigrationGap]:
    """Re-check a user-edited proposal still has required gaps closed enough to attempt v3."""
    remaining = list(proposal.gaps)
    doc = proposal.proposed_document
    if detect_template_version(doc) != "3" and doc.get("schemaVersion") != "3":
        remaining.append(
            MigrationGap(
                field_path="schemaVersion",
                reason_code="schema_version",
                message="Migration result must target schemaVersion 3.",
                user_decision_required=True,
            )
        )
    plan_obj = doc.get("plan")
    plan: dict[str, Any] = plan_obj if isinstance(plan_obj, dict) else {}
    if not plan.get("roles"):
        remaining.append(
            MigrationGap(
                field_path="plan.roles",
                reason_code="roles_required",
                message="Roles are still missing.",
                user_decision_required=True,
            )
        )
    work_packages_obj = plan.get("workPackages")
    work_packages: list[Any] = work_packages_obj if isinstance(work_packages_obj, list) else []
    for index, wp in enumerate(work_packages):
        if not isinstance(wp, dict) or not wp.get("deliverables"):
            remaining.append(
                MigrationGap(
                    field_path=f"plan.workPackages[{index}].deliverables",
                    reason_code="artifact_contracts_required",
                    message="Each work package needs at least one deliverable contract.",
                    user_decision_required=True,
                )
            )
    # Deduplicate by field_path+reason_code while preserving order.
    seen: set[tuple[str, str]] = set()
    unique: list[MigrationGap] = []
    for gap in remaining:
        key = (gap.field_path, gap.reason_code)
        if key in seen:
            continue
        seen.add(key)
        unique.append(gap)
    return unique
