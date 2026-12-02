"""MCP tooling HTTP API (D16) — controlled client surface, not an MCP server."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from agentforge.contracts.tools import (
    McpCancelRequest,
    McpCancelResponse,
    McpCatalogActivateRequest,
    McpCatalogSnapshotView,
    McpOperationView,
    McpReconcileRequest,
    McpReconcileResponse,
    McpServerConfigCreateRequest,
    McpServerListResponse,
    McpServerSummary,
    McpToolDecisionRequest,
    McpToolPrepareRequest,
)
from agentforge.core.config import Settings
from agentforge.queries.authorization import api_principal
from agentforge.storage.database import create_database_engine
from agentforge.storage.uow import unit_of_work_connection
from agentforge.tooling.service import ToolingService, ToolingServiceError

router = APIRouter(prefix="/api/v1", tags=["tools"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _require_engine(request: Request, settings: Settings) -> Any:
    engine = getattr(request.app.state, "database", None) or create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable: Database is not configured")
    return engine


def _map(exc: ToolingServiceError) -> HTTPException:
    status = {
        "unauthorized": 401,
        "forbidden": 403,
        "server_not_found": 404,
        "snapshot_not_found": 404,
        "operation_not_found": 404,
        "run_not_found": 404,
        "tool_binding_inactive": 404,
        "idempotency_conflict": 409,
        "status_version_conflict": 409,
        "config_version_conflict": 409,
        "plan_version_conflict": 409,
        "catalog_stale": 409,
        "action_digest_mismatch": 409,
        "EXECUTION_PROFILE_UNAVAILABLE": 503,
        "BUDGET_UNAVAILABLE": 503,
        "HARD_COST_UNAVAILABLE": 422,
        "signing_key_missing": 503,
        "invalid_status": 409,
        "ownership_unproven": 409,
        "epoch_mismatch": 409,
    }.get(exc.code, 422 if "invalid" in exc.code or "mismatch" in exc.code else 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


@router.post("/tool-servers", response_model=McpServerSummary, status_code=201)
def create_tool_server(
    request: Request,
    body: McpServerConfigCreateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpServerSummary:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).register(principal, body)
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.get("/tool-servers", response_model=McpServerListResponse)
def list_tool_servers(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    limit: int = 20,
    cursor: str | None = None,
) -> McpServerListResponse:
    _ = api_principal()
    engine = _require_engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        return ToolingService(uow.session).list_servers(limit=limit, cursor=cursor)


@router.post("/tool-servers/{server_id}/probes", response_model=McpOperationView, status_code=202)
def probe_tool_server(
    request: Request,
    server_id: str,
    settings: Annotated[Settings, Depends(_settings)],
    expected_config_version: int = 1,
) -> McpOperationView:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).request_probe(
                principal,
                server_id=server_id,
                expected_config_version=expected_config_version,
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.get(
    "/tool-servers/{server_id}/catalogs/{snapshot_id}",
    response_model=McpCatalogSnapshotView,
)
def get_catalog(
    request: Request,
    server_id: str,
    snapshot_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpCatalogSnapshotView:
    _ = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).get_catalog(
                server_id=server_id, snapshot_id=snapshot_id
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.post("/tool-servers/{server_id}/catalogs/{snapshot_id}/activations")
def activate_catalog(
    request: Request,
    server_id: str,
    snapshot_id: str,
    body: McpCatalogActivateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            ids = ToolingService(uow.session).activate(
                principal,
                server_id=server_id,
                snapshot_id=snapshot_id,
                request=body,
            )
            return {"bindingIds": ids}
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.post("/tool-calls/prepare", response_model=McpOperationView, status_code=201)
def prepare_tool_call_api(
    request: Request,
    body: McpToolPrepareRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpOperationView:
    principal = api_principal()
    engine = _require_engine(request, settings)
    workspace_id = f"run:{body.run_id}"
    workspace_root = str(settings.state_dir.resolve())
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).prepare(
                principal,
                body,
                workspace_id=workspace_id,
                workspace_root=workspace_root,
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.post("/tool-operations/{operation_id}/decisions", response_model=McpOperationView)
def decide_tool_operation(
    request: Request,
    operation_id: str,
    body: McpToolDecisionRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpOperationView:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).decide(
                principal, operation_id=operation_id, request=body
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.get("/tool-operations/{operation_id}", response_model=McpOperationView)
def get_tool_operation(
    request: Request,
    operation_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpOperationView:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return ToolingService(uow.session).get_operation(principal, operation_id)
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.post("/tool-operations/{operation_id}/cancel", response_model=McpCancelResponse)
def cancel_tool_operation(
    request: Request,
    operation_id: str,
    body: McpCancelRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpCancelResponse:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            result = ToolingService(uow.session).cancel(
                principal, operation_id=operation_id, reason=body.reason
            )
            return McpCancelResponse(
                operation_id=result.operation_id,
                status=result.status,  # type: ignore[arg-type]
                status_version=result.status_version,
                cancel_requested=result.cancel_requested,
                disposition=result.disposition,
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.post("/tool-operations/{operation_id}/reconcile", response_model=McpReconcileResponse)
def reconcile_tool_operation(
    request: Request,
    operation_id: str,
    body: McpReconcileRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> McpReconcileResponse:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            result = ToolingService(uow.session).reconcile(
                principal, operation_id=operation_id, note=body.note
            )
            return McpReconcileResponse(
                operation_id=result.operation_id,
                status=result.status,  # type: ignore[arg-type]
                disposition=result.disposition,
                note=result.note,
            )
    except ToolingServiceError as exc:
        raise _map(exc) from exc


@router.get("/tool-capabilities")
def tool_capabilities(request: Request) -> dict[str, Any]:
    """Honest transport/auth support matrix — stdio unsupported without sandbox evidence."""
    _ = api_principal()
    _ = request
    return ToolingService.transport_capabilities()
