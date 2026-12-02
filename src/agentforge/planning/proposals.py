"""Proposal generation — rules or model; never writes an effective approved plan."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from agentforge.contracts.plans import (
    CompilationDiagnostic,
    PlanningContext,
    PlanProposal,
    PlanSpec,
    PlanStageDefinition,
    PlanWorkPackageSpec,
    ProposalSource,
    RoutingDecision,
)
from agentforge.contracts.stages import StageGatePolicy
from agentforge.document_artifacts.render_profiles import DEFAULT_PROFILE_ID
from agentforge.storage.models import Run

ProposalSourceChoice = Literal["rules", "model", "auto", "template"]


class ProposalError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _now() -> datetime:
    return datetime.now(UTC)


def _artifact_for_kind(
    kind: str,
    index: int,
    *,
    id_suffix: str = "",
    path_prefix: str | None = None,
    relative_path: str | None = None,
) -> dict[str, Any]:
    path = {
        "markdown": f"outputs/notes_{index}.md",
        "code": f"src/module_{index}.py",
        "pptx": f"outputs/deck_{index}.pptx",
    }.get(kind, f"outputs/artifact_{index}.bin")
    if relative_path:
        path = relative_path.replace("\\", "/")
    elif path_prefix:
        prefix = path_prefix if path_prefix.endswith(("/", "\\")) else path_prefix + "/"
        path = prefix + Path(path).name.replace("\\", "/")
    if kind == "markdown":
        criteria = [
            {
                "id": "doc.sections",
                "description": "Required Markdown sections present",
                "required": True,
            },
            {
                "id": "doc.resources",
                "description": "Markdown resources and anchors resolve in-bundle",
                "required": True,
            },
        ]
        validators = [
            {
                "id": "markdown_structure",
                "version": "1",
                "criterionIds": ["doc.sections"],
                "required": True,
                "config": {
                    "schemaVersion": "1",
                    "requiredSections": ["概述"],
                    "minimumSectionCharacters": 0,
                    "allowRawHtml": False,
                },
            },
            {
                "id": "markdown_resources",
                "version": "1",
                "criterionIds": ["doc.resources"],
                "required": True,
                "config": {
                    "schemaVersion": "1",
                    "externalLinkPolicy": "offline",
                    "allowDataUri": False,
                },
            },
        ]
    elif kind == "pptx":
        criteria = [
            {
                "id": "pptx.package",
                "description": "PPTX package and relationships are safe",
                "required": True,
            },
            {
                "id": "pptx.content",
                "description": "PPTX slides, titles, and notes meet contract",
                "required": True,
            },
            {
                "id": "pptx.render",
                "description": "Fixed-environment all-page render evidence exists",
                "required": True,
            },
            {
                "id": "pptx.layout",
                "description": "Rendered page layout heuristics and visual review gate",
                "required": True,
            },
        ]
        validators = [
            {
                "id": "pptx_package",
                "version": "1",
                "criterionIds": ["pptx.package"],
                "required": True,
                "config": {"schemaVersion": "1", "permittedFeaturesProfile": "pptx-safe-v1"},
            },
            {
                "id": "pptx_content",
                "version": "1",
                "criterionIds": ["pptx.content"],
                "required": True,
                "config": {
                    "schemaVersion": "1",
                    "minSlides": 1,
                    "maxSlides": 50,
                    "requireTitles": True,
                    "requireNotes": True,
                },
            },
            {
                "id": "pptx_render",
                "version": "1",
                "criterionIds": ["pptx.render"],
                "required": True,
                "config": {
                    "schemaVersion": "1",
                    "rendererProfileId": DEFAULT_PROFILE_ID,
                },
            },
            {
                "id": "pptx_layout",
                "version": "1",
                "criterionIds": ["pptx.layout"],
                "required": True,
                "config": {
                    "schemaVersion": "1",
                    "reviewRequiredOnAnomaly": True,
                },
            },
        ]
    else:
        criteria = [
            {
                "id": "acceptance",
                "description": f"Acceptable {kind} deliverable",
                "required": True,
            }
        ]
        validators = [
            {
                "id": "sha256_presence",
                "version": "1",
                "criterionIds": ["acceptance"],
                "required": True,
                "config": {},
            }
        ]
    art_id = f"out_{kind}_{index}{('_' + id_suffix) if id_suffix else ''}"
    return {
        "id": art_id,
        "kind": kind if kind in {"code", "markdown", "pptx"} else "markdown",
        "relativePath": path,
        "required": True,
        "criteria": criteria,
        "validators": validators,
        "independentReview": False,
    }


def _goal_dual_write_scopes(goal: str) -> list[tuple[str, str]] | None:
    """Detect explicit dual write scopes from the goal text.

    Returns [(role_suffix, write_scope), ...] when two distinct product/path
    slices are requested; otherwise None (single-writer default).
    """
    text = (goal or "").casefold()
    pairs: list[tuple[str, str, tuple[str, ...]]] = [
        ("a", "alpha/", ("alpha/", "alpha\\")),
        ("b", "beta/", ("beta/", "beta\\")),
    ]
    found: list[tuple[str, str]] = []
    for suffix, scope, needles in pairs:
        if any(n in text for n in needles):
            found.append((suffix, scope))
    if len(found) >= 2:
        return found
    if ("claude" in text and "deepseek" in text) or (
        "两产品" in text or "dual-product" in text or "dual product" in text
    ):
        return [("a", "alpha/"), ("b", "beta/")]
    return None


def _rules_wants_team(run: Run, dual_scopes: list[tuple[str, str]] | None) -> bool:
    if run.mode == "team":
        return True
    if dual_scopes is not None:
        return True
    goal = (run.goal or "").casefold()
    return any(tok in goal for tok in ("并行", "independent review", "独立审核", "team "))


def build_rules_draft(*, run: Run, context: PlanningContext) -> PlanSpec:
    """Deterministic draft from run goal/outputs. Suggestion only.

    Default remains a single writer. When ``run.mode=team`` or the goal clearly
    asks for dual product/path slices (e.g. alpha/ + beta/), emit two writers
    and team routing so assignment can bind two real profiles.
    """
    kinds = list(run.outputs or ["markdown"])
    deliverables = [_artifact_for_kind(str(kind), i) for i, kind in enumerate(kinds)]
    write_scopes = sorted({str(d["relativePath"]).rsplit("/", 1)[0] + "/" for d in deliverables})
    if not write_scopes:
        write_scopes = ["outputs/"]
    dual = _goal_dual_write_scopes(str(run.goal or ""))
    team = _rules_wants_team(run, dual)

    if team and dual is not None:
        roles = []
        work_packages = []
        for suffix, scope in dual:
            role_id = f"role_writer_{suffix}"
            # T0 software slice: alpha/add.py + beta/mul.py as code contracts.
            if scope == "alpha/" and (
                "add.py" in str(run.goal or "").casefold()
                or "alpha/" in str(run.goal or "").casefold()
            ):
                role_deliverables = [
                    _artifact_for_kind("code", 0, id_suffix=suffix, relative_path="alpha/add.py")
                ]
            elif scope == "beta/" and (
                "mul.py" in str(run.goal or "").casefold()
                or "beta/" in str(run.goal or "").casefold()
            ):
                role_deliverables = [
                    _artifact_for_kind("code", 0, id_suffix=suffix, relative_path="beta/mul.py")
                ]
            else:
                role_deliverables = [
                    _artifact_for_kind(str(kind), i, id_suffix=suffix, path_prefix=scope)
                    for i, kind in enumerate(kinds)
                ]
            roles.append(
                {
                    "roleId": role_id,
                    "responsibilities": f"Produce deliverables under {scope}",
                    "requiredCapabilities": ["write_files"],
                    "readScopes": ["src/", "inputs/", scope],
                    "writeScopes": [scope],
                    "budget": {},
                    "independentReview": False,
                    "requireUserDecisionOnGate": False,
                }
            )
            work_packages.append(
                {
                    "id": f"wp_deliver_{suffix}",
                    "stageId": "stg_impl",
                    "objective": f"{run.goal} [{scope}]",
                    "ownerRoleId": role_id,
                    "dependsOn": [],
                    "inputs": [],
                    "deliverables": role_deliverables,
                    "readScopes": ["src/", "inputs/", scope],
                    "writeScopes": [scope],
                    "toolPolicyId": "restricted",
                    "maxRepairRounds": 3,
                }
            )
        routing_mode = "team"
        routing_reason = "rules: dual write scopes / team mode → two writers"
        required_wps = [wp["id"] for wp in work_packages]
    elif team:
        # team requested but no path split — disjoint scopes so compile stays valid.
        scope_a, scope_b = "outputs/writer_a/", "outputs/writer_b/"
        deliverables_a = [
            _artifact_for_kind(str(kind), i, id_suffix="a", path_prefix=scope_a)
            for i, kind in enumerate(kinds)
        ]
        deliverables_b = [
            _artifact_for_kind(str(kind), i, id_suffix="b", path_prefix=scope_b)
            for i, kind in enumerate(kinds)
        ]
        roles = [
            {
                "roleId": "role_writer_a",
                "responsibilities": "Primary deliverables",
                "requiredCapabilities": ["write_files"],
                "readScopes": ["src/", "inputs/", scope_a],
                "writeScopes": [scope_a],
                "budget": {},
                "independentReview": False,
                "requireUserDecisionOnGate": False,
            },
            {
                "roleId": "role_writer_b",
                "responsibilities": "Secondary / parallel deliverables",
                "requiredCapabilities": ["write_files"],
                "readScopes": ["src/", "inputs/", scope_b],
                "writeScopes": [scope_b],
                "budget": {},
                "independentReview": False,
                "requireUserDecisionOnGate": False,
            },
        ]
        work_packages = [
            {
                "id": "wp_deliver_a",
                "stageId": "stg_impl",
                "objective": run.goal,
                "ownerRoleId": "role_writer_a",
                "dependsOn": [],
                "inputs": [],
                "deliverables": deliverables_a,
                "readScopes": ["src/", "inputs/", scope_a],
                "writeScopes": [scope_a],
                "toolPolicyId": "restricted",
                "maxRepairRounds": 3,
            },
            {
                "id": "wp_deliver_b",
                "stageId": "stg_impl",
                "objective": f"{run.goal} [parallel]",
                "ownerRoleId": "role_writer_b",
                "dependsOn": [],
                "inputs": [],
                "deliverables": deliverables_b,
                "readScopes": ["src/", "inputs/", scope_b],
                "writeScopes": [scope_b],
                "toolPolicyId": "restricted",
                "maxRepairRounds": 3,
            },
        ]
        routing_mode = "team"
        routing_reason = "rules: team mode → two writers (scopes may need user revise)"
        required_wps = ["wp_deliver_a", "wp_deliver_b"]
    else:
        roles = [
            {
                "roleId": "role_writer",
                "responsibilities": "Produce required deliverables",
                "requiredCapabilities": ["write_files"],
                "readScopes": ["src/", "inputs/"],
                "writeScopes": write_scopes,
                "budget": {},
                "independentReview": False,
                "requireUserDecisionOnGate": False,
            }
        ]
        work_packages = [
            {
                "id": "wp_deliver",
                "stageId": "stg_impl",
                "objective": run.goal,
                "ownerRoleId": "role_writer",
                "dependsOn": [],
                "inputs": [],
                "deliverables": deliverables,
                "readScopes": ["src/", "inputs/"],
                "writeScopes": write_scopes,
                "toolPolicyId": "restricted",
                "maxRepairRounds": 3,
            }
        ]
        routing_mode = "single"
        routing_reason = "rules: default single writer until user revises"
        required_wps = ["wp_deliver"]

    payload = {
        "goal": run.goal,
        "constraints": ["planning_readonly"],
        "baselineId": context.baseline_id,
        "inputIds": list(context.input_ids),
        "routing": {
            "mode": routing_mode,
            "reason": routing_reason,
            "ruleVersion": "rules-v2",
            "modelReviewCount": 0,
        },
        "roles": roles,
        "workPackages": work_packages,
        "stages": [
            {
                "stageId": "stg_impl",
                "dependencies": [],
                "requiredWorkPackages": required_wps,
                "gatePolicy": {
                    "policy": "stage_atomic",
                    "version": 1,
                    "requiredReviewRoles": [],
                    "requireUserDecision": True,
                    "maxRepairRounds": 3,
                },
            }
        ],
        "gatePolicyVersion": 1,
        "resourceEstimate": {
            "basis": "rules-heuristic",
            "uncertainties": ["model_not_used"],
        },
    }
    if team and dual is not None:
        # Minimal host-authorized check list for T0 software slices (not container Runner).
        payload["integrationPolicy"] = {
            "policyRef": "t0-dual-host-pytest",
            "executionMode": "host_authorized",
            "checks": [
                {
                    "checkId": "python_pytest",
                    "checkVersion": "v1",
                    "config": {"testPaths": ["tests"], "minimumCollectedTests": 1},
                }
            ],
            "requiredReviewRoles": [],
        }
    return PlanSpec.model_validate(payload)


class ProposalGenerator:
    """Produces PlanProposal candidates. Cannot approve, escalate capabilities, or start agents."""

    def __init__(
        self,
        *,
        model_invoke: Callable[..., Any] | None = None,
    ) -> None:
        self._model_invoke = model_invoke

    def generate(
        self,
        *,
        run: Run,
        context: PlanningContext,
        source: ProposalSourceChoice = "auto",
    ) -> PlanProposal:
        resolved = self._resolve_source(run, source)
        if resolved == "model":
            return self._generate_model(run=run, context=context)
        draft = build_rules_draft(run=run, context=context)
        return PlanProposal(
            proposal_id=f"pprop_{uuid.uuid4().hex[:20]}",
            run_id=run.id,
            context_id=context.context_id,
            source="rules",
            model_call_id=None,
            draft=draft,
            diagnostics=[],
            created_at=_now(),
        )

    def _resolve_source(self, run: Run, source: ProposalSourceChoice) -> ProposalSource:
        if source == "rules":
            return "rules"
        if source == "model":
            if not run.planning_provider_profile_id:
                raise ProposalError(
                    "planning_provider_required",
                    "Model planning requested but planningProviderProfileId is not configured",
                )
            if self._model_invoke is None:
                raise ProposalError(
                    "model_gateway_unavailable",
                    "Model planning requested but ModelGateway is not wired",
                )
            return "model"
        # auto: prefer rules; only use model when provider + gateway are both present
        if run.planning_provider_profile_id and self._model_invoke is not None:
            return "model"
        return "rules"

    def _generate_model(self, *, run: Run, context: PlanningContext) -> PlanProposal:
        assert self._model_invoke is not None
        # Caller must have built a real ContextManifest before setting context_manifest_id.
        if context.context_manifest_id is None:
            raise ProposalError(
                "context_manifest_required",
                "Model planning requires a real ContextManifest; refusing to fake one",
            )
        result = self._model_invoke(run=run, context=context)
        model_call_id = None
        draft: PlanSpec
        diagnostics: list[CompilationDiagnostic] = []
        if isinstance(result, PlanSpec):
            draft = result
        elif isinstance(result, dict):
            model_call_id = result.get("modelCallId") or result.get("model_call_id")
            raw_draft = result.get("draft") or result.get("planSpec") or result
            try:
                draft = PlanSpec.model_validate(raw_draft)
            except Exception as exc:
                # Limited structural repair: fall back to rules draft + diagnostic.
                draft = build_rules_draft(run=run, context=context)
                diagnostics.append(
                    CompilationDiagnostic(
                        code="model_structure_invalid",
                        severity="error",
                        message=f"Model draft invalid; rules fallback used ({exc})",
                        suggested_resolution="Revise manually or retry with budget",
                    )
                )
        else:
            raise ProposalError("model_result_invalid", "Model invoke returned unsupported type")
        # Ensure routing records that a model pass occurred when successful parse.
        if not diagnostics:
            routing = draft.routing.model_copy(
                update={"model_review_count": max(1, draft.routing.model_review_count)}
            )
            draft = draft.model_copy(update={"routing": routing})
        return PlanProposal(
            proposal_id=f"pprop_{uuid.uuid4().hex[:20]}",
            run_id=run.id,
            context_id=context.context_id,
            source="model",
            model_call_id=str(model_call_id) if model_call_id else None,
            draft=draft,
            diagnostics=diagnostics,
            created_at=_now(),
        )


# Re-export symbols used by tests / callers for fixture building
__all__ = [
    "ProposalError",
    "ProposalGenerator",
    "ProposalSourceChoice",
    "build_rules_draft",
    "PlanSpec",
    "PlanStageDefinition",
    "PlanWorkPackageSpec",
    "RoutingDecision",
    "StageGatePolicy",
]
