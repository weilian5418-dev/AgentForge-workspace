"""Metrics / alerts / observability status (D18-08 / D18-10)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request, Response
from starlette.exceptions import HTTPException

from agentforge.capacity.admission import evaluate_resource_admission
from agentforge.core.config import Settings
from agentforge.observability.alerts import ack_alert, evaluate_alert_rules, list_alerts
from agentforge.observability.collectors import (
    observability_status,
    refresh_collector_snapshot,
)
from agentforge.observability.metrics import build_metrics_registry, serve_metrics_snapshot
from agentforge.observability.slis import evaluate_goal_set, reference_goal_set
from agentforge.queries.authorization import AuthenticatedPrincipal, api_principal

router = APIRouter(tags=["observability"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthenticatedPrincipal):
        return principal
    return api_principal()


def _client_host(request: Request) -> str:
    if request.client is None:
        return ""
    return request.client.host or ""


def _require_local_or_metrics_scope(request: Request, principal: AuthenticatedPrincipal) -> None:
    host = _client_host(request)
    if host in {"127.0.0.1", "::1", "localhost", "testclient"}:
        return
    if "metrics_read" in principal.scopes or "observability" in principal.scopes:
        return
    raise HTTPException(403, "forbidden: metrics limited to loopback or metrics_read scope")


@router.get("/metrics")
def get_metrics(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
) -> Response:
    """Serve Prometheus text from cache only — no DB doctor/native probes."""
    _require_local_or_metrics_scope(request, _principal(request))
    build_metrics_registry()
    # Refresh disk-only cheap signals; do not query queue/DB here.
    refresh_collector_snapshot(state_dir=settings.state_dir, force=False)
    body = serve_metrics_snapshot()
    return Response(content=body, media_type="text/plain; version=0.0.4; charset=utf-8")


@router.get("/api/v1/observability/status")
def get_observability_status(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    refresh_collector_snapshot(state_dir=settings.state_dir, force=False)
    goals = reference_goal_set()
    return {
        **observability_status(),
        "goalSet": goals.model_dump(mode="json", by_alias=True),
        "goalEvaluation": evaluate_goal_set(goals, measurements={}),
        "resourceAdmission": evaluate_resource_admission(settings, intent="status").as_dict(),
    }


@router.get("/api/v1/alerts")
def get_alerts(request: Request) -> dict[str, object]:
    _ = _principal(request)
    evaluated = evaluate_alert_rules()
    return {
        "alerts": list_alerts(),
        "evaluation": evaluated,
        "note": "ack does not approve tasks or replay work",
    }


@router.post("/api/v1/alerts/{fingerprint}/ack")
def post_ack_alert(request: Request, fingerprint: str) -> dict[str, object]:
    principal = _principal(request)
    try:
        return ack_alert(fingerprint=fingerprint, actor_ref=principal.actor_ref)
    except KeyError as exc:
        raise HTTPException(404, f"not_found: {fingerprint}") from exc
