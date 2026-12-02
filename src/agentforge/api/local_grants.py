"""Loopback directory-grant helper — same authority as CLI, never anonymous path open."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from starlette.exceptions import HTTPException

from agentforge.api.loopback_guard import assert_loopback
from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, ShortText
from agentforge.contracts.grants import DirectoryGrant, DirectoryGrantCreateRequest
from agentforge.core.config import Settings
from agentforge.local.folder_picker import (
    FolderPickCancelled,
    FolderPickUnsupported,
    pick_folder,
)
from agentforge.projects.grants import GrantError, create_directory_grant, get_directory_grant
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1/local", tags=["local-grants"])


class LocalDirectoryGrantCreateRequest(ApiInputModel):
    """Browser may call only on loopback with Bearer + explicit double confirmation."""

    root_path: ShortText
    confirm_root_path: ShortText
    i_authorize_this_directory: bool = Field(strict=True)
    environment_id: OpaqueId | None = None
    display_label: str | None = Field(default=None, max_length=256)


class LocalGrantBridgeStatus(ContractModel):
    available: bool = Field(strict=True)
    loopback_only: bool = Field(default=True, strict=True)
    requires_explicit_confirm: bool = Field(default=True, strict=True)
    note: ShortText | None = None


class LocalDirectoryPickResponse(ContractModel):
    root_path: ShortText


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _require_engine(request: Request, settings: Settings) -> Any:
    if settings.database_url is None or request.app.state.database is None:
        raise HTTPException(503, "Database is not configured")
    return request.app.state.database


def _map_grant_error(exc: GrantError) -> HTTPException:
    status = {
        "grant_not_found": 404,
        "grant_revoked": 403,
        "directory_replaced": 409,
        "path_not_absolute": 422,
        "root_unresolvable": 422,
        "root_not_directory": 422,
        "unc_unsupported": 422,
        "environment_not_found": 404,
    }.get(exc.code, 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


@router.get("/directory-grants/bridge", response_model=LocalGrantBridgeStatus)
def bridge_status(request: Request) -> LocalGrantBridgeStatus:
    """FE probes whether the local authorize button can be offered."""
    assert_loopback(request, bridge="directory_grant_bridge")
    return LocalGrantBridgeStatus.model_validate(
        {
            "available": True,
            "loopbackOnly": True,
            "requiresExplicitConfirm": True,
            "note": "Uses the same create_directory_grant path as CLI; not a public path API.",
        }
    )


@router.post("/directory-grants/pick", response_model=LocalDirectoryPickResponse)
def pick_local_directory(request: Request) -> LocalDirectoryPickResponse:
    """Open a native folder dialog on the API host (loopback + Bearer only)."""
    assert_loopback(request, bridge="directory_grant_bridge")
    picker = getattr(request.app.state, "folder_picker", None) or pick_folder
    try:
        result = picker()
    except FolderPickCancelled as exc:
        raise HTTPException(409, "folder_pick_cancelled: User cancelled folder selection") from exc
    except FolderPickUnsupported as exc:
        raise HTTPException(
            501,
            f"folder_pick_unsupported: {exc}; enter an absolute path manually",
        ) from exc
    return LocalDirectoryPickResponse.model_validate({"rootPath": result.root_path})


@router.post("/directory-grants", response_model=DirectoryGrant)
def create_local_directory_grant(
    request: Request,
    body: LocalDirectoryGrantCreateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> DirectoryGrant:
    assert_loopback(request, bridge="directory_grant_bridge")
    if not body.i_authorize_this_directory:
        raise HTTPException(
            422,
            "confirmation_required: Set iAuthorizeThisDirectory=true after reviewing the path",
        )
    if body.root_path.strip() != body.confirm_root_path.strip():
        raise HTTPException(
            422,
            "confirm_mismatch: rootPath and confirmRootPath must match exactly",
        )
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return create_directory_grant(
                uow.session,
                DirectoryGrantCreateRequest.model_validate(
                    {
                        "rootPath": body.root_path.strip(),
                        "environmentId": body.environment_id,
                        "displayLabel": body.display_label,
                    }
                ),
            )
    except GrantError as exc:
        raise _map_grant_error(exc) from exc


@router.get("/directory-grants/{grant_id}", response_model=DirectoryGrant)
def get_local_directory_grant(
    request: Request,
    grant_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> DirectoryGrant:
    assert_loopback(request, bridge="directory_grant_bridge")
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return get_directory_grant(uow.session, grant_id)
    except GrantError as exc:
        raise _map_grant_error(exc) from exc
