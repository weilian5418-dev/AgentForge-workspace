"""Evidence inspect / export API (D18-06)."""

from __future__ import annotations

from typing import Annotated, cast

from fastapi import APIRouter, Depends, Query, Request, Response
from starlette.exceptions import HTTPException

from agentforge.contracts.evidence import EvidenceExportRequest, EvidenceRef
from agentforge.core.config import Settings
from agentforge.evidence.authorization import EvidenceAuthError
from agentforge.evidence.export import download_authorized_bundle, prepare_evidence_export
from agentforge.evidence.resolver import resolve_failure
from agentforge.evidence.snapshots import build_run_evidence_snapshot
from agentforge.queries.authorization import AuthenticatedPrincipal, api_principal
from agentforge.storage.database import create_database_engine
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1", tags=["evidence"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if isinstance(principal, AuthenticatedPrincipal):
        return principal
    return api_principal()


@router.get("/runs/{run_id}/evidence")
def get_run_evidence(
    request: Request,
    run_id: str,
    settings: Annotated[Settings, Depends(_settings)],
    depth: Annotated[int, Query(ge=0, le=4)] = 1,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
) -> dict[str, object]:
    engine = create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable")
    try:
        with unit_of_work_connection(engine) as uow:
            page = build_run_evidence_snapshot(
                uow.session,
                _principal(request),
                run_id=run_id,
                depth=depth,
                limit=limit,
            )
            return page.model_dump(mode="json", by_alias=True)
    except EvidenceAuthError as exc:
        status = {"not_found": 404, "unauthorized": 401, "forbidden": 403}.get(exc.code, 400)
        raise HTTPException(status, f"{exc.code}: {exc.message}") from exc


@router.get("/operations/{kind}/{operation_id}/timeline")
def get_operation_timeline(
    request: Request,
    kind: str,
    operation_id: str,
    settings: Annotated[Settings, Depends(_settings)],
    run_id: Annotated[str, Query()],
) -> dict[str, object]:
    engine = create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable")
    allowed = {
        "run",
        "operation",
        "event",
        "message",
        "approval",
        "stop",
        "candidate_set",
        "manifest",
        "acceptance",
    }
    if kind not in allowed:
        raise HTTPException(400, "invalid_request: unsupported operation kind")
    try:
        with unit_of_work_connection(engine) as uow:
            view = resolve_failure(
                uow.session,
                _principal(request),
                operation_or_event_ref=EvidenceRef(
                    kind=kind,  # type: ignore[arg-type]
                    id=operation_id,
                    run_id=run_id,
                ),
            )
            return view.model_dump(mode="json", by_alias=True)
    except EvidenceAuthError as exc:
        status = {"not_found": 404, "unauthorized": 401, "forbidden": 403}.get(exc.code, 400)
        raise HTTPException(status, f"{exc.code}: {exc.message}") from exc
    except ValueError as exc:
        raise HTTPException(400, f"invalid_request: {exc}") from exc


@router.post("/evidence-exports", status_code=202)
def create_evidence_export(
    request: Request,
    body: EvidenceExportRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, object]:
    engine = create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable")
    try:
        with unit_of_work_connection(engine) as uow:
            view = prepare_evidence_export(
                uow.session,
                _principal(request),
                body,
                state_dir=settings.state_dir,
            )
            return view.model_dump(mode="json", by_alias=True)
    except EvidenceAuthError as exc:
        status = {"not_found": 404, "unauthorized": 401, "forbidden": 403}.get(exc.code, 400)
        raise HTTPException(status, f"{exc.code}: {exc.message}") from exc


@router.get("/evidence-exports/{export_id}")
def get_evidence_export(
    request: Request,
    export_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> Response:
    engine = create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable")
    try:
        with unit_of_work_connection(engine) as uow:
            view, data = download_authorized_bundle(
                uow.session,
                _principal(request),
                export_id=export_id,
                state_dir=settings.state_dir,
            )
            headers = {
                "X-Evidence-Export-Id": export_id,
                "X-Evidence-Manifest-Hash": view.bundle.manifest_hash if view.bundle else "",
                "X-Content-Type-Options": "nosniff",
            }
            return Response(
                content=data,
                media_type="application/json",
                headers=headers,
            )
    except EvidenceAuthError as exc:
        status = {
            "not_found": 404,
            "unauthorized": 401,
            "forbidden": 403,
            "integrity_error": 409,
        }.get(exc.code, 400)
        raise HTTPException(status, f"{exc.code}: {exc.message}") from exc
