"""Capacity experiment preview API (D18-14)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from agentforge.capacity.analysis import analyze_capacity_result
from agentforge.capacity.environment import capture_environment_manifest
from agentforge.capacity.runner import run_arrival_workload
from agentforge.capacity.workloads import WorkloadLayer, plan_capacity_experiment
from agentforge.contracts.base import ApiInputModel
from agentforge.contracts.common import ShortText
from agentforge.core.config import Settings
from agentforge.queries.authorization import AuthenticatedPrincipal, api_principal

router = APIRouter(prefix="/api/v1/capacity-experiments", tags=["capacity"])


class CapacityPreviewRequest(ApiInputModel):
    layer: WorkloadLayer = "control_plane"
    name: ShortText = "capacity-preview"
    arrival_rate_per_second: float | None = None
    concurrency: int | None = None
    execute: bool = False
    authorize_load: bool = False


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthenticatedPrincipal):
        return principal
    return api_principal()


@router.post("/preview")
def preview_capacity(
    request: Request,
    body: CapacityPreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    if body.execute:
        raise HTTPException(400, "invalid_request: use /start with authorizeLoad")
    plan = plan_capacity_experiment(
        layer=body.layer,
        name=body.name,
        arrival_rate_per_second=body.arrival_rate_per_second,
        concurrency=body.concurrency,
    )
    return {
        "plan": plan,
        "environment": capture_environment_manifest(state_dir=settings.state_dir),
        "execute": False,
    }


@router.post("/{experiment_name}/start")
def start_capacity(
    request: Request,
    experiment_name: str,
    body: CapacityPreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    if not body.authorize_load:
        raise HTTPException(403, "not_authorized: authorizeLoad required")
    if body.layer != "control_plane":
        raise HTTPException(
            400,
            "blocked: real_product/mixed_fault start requires separate product authorization",
        )
    plan = plan_capacity_experiment(
        layer="control_plane",
        name=experiment_name,
        arrival_rate_per_second=body.arrival_rate_per_second or 50.0,
        warmup_seconds=0.2,
        stable_seconds=0.5,
        cooldown_seconds=0.1,
    )
    # Synthetic no-op requests — never hits native products.
    result = run_arrival_workload(plan=plan, request_fn=lambda: (True, 0.001))
    analysis = analyze_capacity_result(result)
    return {
        "result": result,
        "analysis": analysis,
        "environment": capture_environment_manifest(state_dir=settings.state_dir),
        "note": "synthetic control-plane only; not real agent capacity",
    }
