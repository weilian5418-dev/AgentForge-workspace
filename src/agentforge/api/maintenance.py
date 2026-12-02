"""Cleanup preview / apply API (D18-16～18)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Request
from starlette.exceptions import HTTPException

from agentforge.contracts.lifecycle import CleanupApplyRequest, CleanupPreviewRequest
from agentforge.core.config import Settings
from agentforge.lifecycle.planner import CleanupPlanError, preview_cleanup
from agentforge.lifecycle.repository import LifecycleRepository
from agentforge.queries.authorization import AuthenticatedPrincipal, api_principal
from agentforge.storage.database import create_database_engine
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1/cleanup", tags=["cleanup"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthenticatedPrincipal):
        return principal
    return api_principal()


@router.post("/previews")
def create_cleanup_preview(
    request: Request,
    body: CleanupPreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    principal = _principal(request)
    engine = create_database_engine(settings)
    try:
        if engine is None:
            preview = preview_cleanup(
                None,
                principal,
                policy_version=body.policy_version,
                scope=body.scope,
            )
        else:
            with unit_of_work_connection(engine) as uow:
                preview = preview_cleanup(
                    uow.session,
                    principal,
                    policy_version=body.policy_version,
                    scope=body.scope,
                )
        LifecycleRepository(state_dir=settings.state_dir).save_preview(preview)
        return preview.model_dump(mode="json", by_alias=True)
    except CleanupPlanError as exc:
        status = {"unauthorized": 401, "forbidden": 403}.get(exc.code, 400)
        raise HTTPException(status, f"{exc.code}: {exc.message}") from exc


@router.post("/previews/{preview_id}/apply")
def apply_cleanup_preview(
    request: Request,
    preview_id: str,
    body: CleanupApplyRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    repo = LifecycleRepository(state_dir=settings.state_dir)
    preview = repo.get_preview(preview_id)
    if preview is None or body.preview_id != preview_id:
        raise HTTPException(404, f"not_found: {preview_id}")
    if body.preview_hash != preview.preview_hash:
        raise HTTPException(409, "conflict: stale previewHash")
    if not body.approve:
        raise HTTPException(403, "not_authorized: approve required")
    if body.allow_physical_delete and not preview.physical_delete_allowed:
        raise HTTPException(403, "physical_delete_forbidden: coverage incomplete")
    # First release: apply without physical delete unless coverage complete AND explicit.
    # Do not run mutating GC from API without DB + store wiring in this handler.
    from agentforge.contracts.lifecycle import CleanupOperationView

    op = CleanupOperationView(
        operation_id="clop_" + preview_id.removeprefix("cprev_"),
        status="approved",
        preview_id=preview.preview_id,
        preview_hash=preview.preview_hash,
        deleted=[],
        protected=[
            i.object_hash or i.resource_id or "" for i in preview.items if i.decision == "protected"
        ],
        failed=[],
        bytes_deleted=0,
        candidate_state_mutated=False,
        detail=(
            "approved_no_physical_sweep"
            if not body.allow_physical_delete
            else "physical_sweep_requires_isolated_executor_run"
        ),
    )
    repo.save_operation(op)
    return op.model_dump(mode="json", by_alias=True)


@router.get("/operations/{operation_id}")
def get_cleanup_operation(
    request: Request,
    operation_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    _ = _principal(request)
    op = LifecycleRepository(state_dir=settings.state_dir).get_operation(operation_id)
    if op is None:
        raise HTTPException(404, f"not_found: {operation_id}")
    return op.model_dump(mode="json", by_alias=True)
