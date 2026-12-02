"""Evaluation preview / start / report API (D18-11～13)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from agentforge.contracts.evaluation import EvaluationPreviewRequest, EvaluationStartRequest
from agentforge.core.config import Settings
from agentforge.evaluation.authorization import EvaluationAuthError, authorize_plan_execution
from agentforge.evaluation.cases import builtin_first_suite
from agentforge.evaluation.plans import freeze_experiment_plan, rehash_plan_body
from agentforge.evaluation.reports import build_experiment_report
from agentforge.evaluation.repository import EvaluationRepository
from agentforge.evaluation.runner import start_experiment_trials
from agentforge.queries.authorization import AuthenticatedPrincipal, api_principal

router = APIRouter(prefix="/api/v1/evaluations", tags=["evaluations"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthenticatedPrincipal):
        return principal
    return api_principal()


def _repo(settings: Settings) -> EvaluationRepository:
    return EvaluationRepository(state_dir=settings.state_dir)


@router.post("/preview")
def preview_evaluation(
    request: Request,
    body: EvaluationPreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    if body.execute:
        raise HTTPException(400, "invalid_request: preview cannot execute")
    suite = builtin_first_suite()
    plan = freeze_experiment_plan(
        suite=suite,
        case_ids=body.case_ids,
        strategies=body.strategies,
        repeats_per_strategy=body.repeats_per_strategy,
        schedule_seed=body.schedule_seed,
    )
    _repo(settings).save_plan(plan)
    return {
        "plan": plan.model_dump(mode="json", by_alias=True),
        "execute": False,
        "note": "plan frozen; start requires explicit acks",
    }


@router.post("/{plan_id}/start")
def start_evaluation(
    request: Request,
    plan_id: str,
    body: EvaluationStartRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    repo = _repo(settings)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, f"not_found: {plan_id}")
    if body.plan_hash != plan.plan_hash or body.plan_id != plan.plan_id:
        raise HTTPException(409, "conflict: planHash/planId mismatch")
    if rehash_plan_body(plan) != plan.plan_hash:
        raise HTTPException(409, "conflict: plan body drifted")
    try:
        authorized = authorize_plan_execution(
            plan,
            authorization_ack=body.authorization_ack,
            budget_ack=body.budget_ack,
            real_product_ack=body.real_product_ack,
        )
    except EvaluationAuthError as exc:
        raise HTTPException(403, f"{exc.code}: {exc.message}") from exc
    repo.save_plan(authorized)
    # Formal hook absent in API process → trials start with pending placeholders only.
    trials = start_experiment_trials(repo, authorized, create_run=None)
    return {
        "plan": authorized.model_dump(mode="json", by_alias=True),
        "trialCount": len(trials),
        "trials": [t.model_dump(mode="json", by_alias=True) for t in trials],
        "note": "driver does not forge Run.completed or acceptance",
    }


@router.get("/{plan_id}/report")
def evaluation_report(
    request: Request,
    plan_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    repo = _repo(settings)
    plan = repo.get_plan(plan_id)
    if plan is None:
        raise HTTPException(404, f"not_found: {plan_id}")
    trials = repo.list_trials(plan.plan_id)
    # Also gather by experiment id convention
    if not trials:
        trials = repo.list_trials("exp_" + plan.plan_id.removeprefix("eplan_"))
    report = build_experiment_report(plan=plan, trials=trials, measured=False)
    return report
