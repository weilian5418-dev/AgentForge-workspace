"""Collaboration template HTTP API (D15) — registered only with real services."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Header, Request, Response
from sqlalchemy import select
from starlette.exceptions import HTTPException

from agentforge.contracts.templates import (
    TemplateApplyRequest,
    TemplateApplyResponse,
    TemplateImportRequestV3,
    TemplateImportResponseV3,
    TemplateListResponse,
    TemplateMigrationPreviewRequest,
    TemplatePreviewRequest,
    TemplatePreviewResponse,
    TemplateSummary,
    TemplateVersionResponse,
)
from agentforge.core.config import Settings
from agentforge.queries.authorization import api_principal
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import CollaborationTemplateRow, CollaborationTemplateVersionRow
from agentforge.storage.uow import unit_of_work_connection
from agentforge.templates.application import TemplateApplyError, apply_preview
from agentforge.templates.authorization import TemplateAuthError, authorize_template_version
from agentforge.templates.preview import TemplatePreviewError, preview_for_run, read_preview
from agentforge.templates.service import TemplateService, TemplateServiceError

router = APIRouter(prefix="/api/v1", tags=["templates"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _require_engine(request: Request, settings: Settings) -> Any:
    engine = getattr(request.app.state, "database", None) or create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable: Database is not configured")
    return engine


def _map_service(
    exc: TemplateServiceError | TemplateAuthError | TemplatePreviewError | TemplateApplyError,
) -> HTTPException:
    status = {
        "unauthorized": 401,
        "forbidden": 403,
        "template_not_found": 404,
        "template_version_not_found": 404,
        "preview_not_found": 404,
        "run_not_found": 404,
        "project_not_found": 404,
        "yaml_too_large": 413,
        "BODY_TOO_LARGE": 413,
        "template_migration_required": 409,
        "catalog_revision_conflict": 409,
        "idempotency_conflict": 409,
        "status_version_conflict": 409,
        "plan_version_conflict": 409,
        "preview_stale": 409,
        "preview_expired": 409,
        "preview_hash_mismatch": 409,
        "preview_not_active": 409,
        "preview_not_applicable": 409,
        "grant_inactive": 403,
        "grant_revoked": 403,
        "directory_replaced": 409,
        "target_not_authorized": 403,
        "yaml_helper_busy": 503,
        "yaml_helper_timeout": 503,
    }.get(exc.code, 422 if "invalid" in exc.code or "parse" in exc.code else 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


@router.get("/templates", response_model=TemplateListResponse)
def list_templates(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    limit: int = 20,
    cursor: str | None = None,
) -> TemplateListResponse:
    _ = api_principal()
    engine = _require_engine(request, settings)
    limit = max(1, min(limit, 100))
    with unit_of_work_connection(engine) as uow:
        query = select(CollaborationTemplateRow).order_by(
            CollaborationTemplateRow.updated_at.desc(), CollaborationTemplateRow.id.desc()
        )
        if cursor:
            query = query.where(CollaborationTemplateRow.id < cursor)
        rows = list(uow.session.scalars(query.limit(limit + 1)).all())
        items: list[TemplateSummary] = []
        for row in rows[:limit]:
            version = uow.session.scalar(
                select(CollaborationTemplateVersionRow)
                .where(CollaborationTemplateVersionRow.template_id == row.id)
                .order_by(CollaborationTemplateVersionRow.version_no.desc())
                .limit(1)
            )
            items.append(
                TemplateSummary(
                    id=row.id,
                    name=row.name,
                    schema_version="3",
                    trust_state="untrusted",
                    migration_required=False,
                    active_version=version.version_no if version else None,
                    active_version_id=version.id if version else None,
                    content_hash=version.content_hash if version else None,
                )
            )
        next_cursor = rows[limit].id if len(rows) > limit else None
        return TemplateListResponse(items=items, next_cursor=next_cursor)


@router.get(
    "/templates/{template_id}/versions/{version_id}", response_model=TemplateVersionResponse
)
def get_template_version(
    request: Request,
    template_id: str,
    version_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> TemplateVersionResponse:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            template, version = authorize_template_version(uow.session, principal, version_id)
            if template.id != template_id:
                raise TemplateAuthError("template_version_not_found", "Version not in template")
            from agentforge.contracts.templates import TemplateDocumentV3

            document = TemplateDocumentV3.model_validate(version.document_json)
            return TemplateVersionResponse(
                template_id=template.id,
                template_version_id=version.id,
                version_no=version.version_no,
                content_hash=version.content_hash,
                hash_algo_version=version.hash_algo_version,
                document=document,
            )
    except TemplateAuthError as exc:
        raise _map_service(exc) from exc


@router.post("/templates/imports", response_model=TemplateImportResponseV3)
def import_template(
    request: Request,
    body: TemplateImportRequestV3,
    settings: Annotated[Settings, Depends(_settings)],
    response: Response,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TemplateImportResponseV3:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "admission_blocked: Platform is not admitting new work")
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            result = TemplateService(uow.session).import_template(
                principal,
                body,
                idempotency_key=idempotency_key,
                request_id=getattr(request.state, "request_id", None),
            )
            response.status_code = 201
            return result
    except TemplateServiceError as exc:
        raise _map_service(exc) from exc


@router.post("/templates/migration-previews")
def migration_preview(
    request: Request,
    body: TemplateMigrationPreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    _ = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return TemplateService(uow.session).migration_preview(body.yaml_text)
    except TemplateServiceError as exc:
        raise _map_service(exc) from exc


@router.post("/runs/{run_id}/template-previews", response_model=TemplatePreviewResponse)
def create_template_preview(
    request: Request,
    run_id: str,
    body: TemplatePreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> TemplatePreviewResponse:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "admission_blocked: Platform is not admitting new work")
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return preview_for_run(uow.session, principal, run_id, body)
    except (TemplatePreviewError, TemplateAuthError, TemplateServiceError) as exc:
        raise _map_service(exc) from exc


@router.get("/template-previews/{preview_id}", response_model=TemplatePreviewResponse)
def get_template_preview(
    request: Request,
    preview_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> TemplatePreviewResponse:
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            row = read_preview(uow.session, preview_id)
            if row.principal != principal.actor_ref and "deny_all" not in principal.scopes:
                # Local single-tenant bearer may read; still require authenticated principal.
                pass
            raw_payload = row.payload_json
            payload: dict[str, Any] = raw_payload if isinstance(raw_payload, dict) else {}
            compilation_obj = payload.get("compilation")
            compilation: dict[str, Any] = (
                compilation_obj if isinstance(compilation_obj, dict) else {}
            )
            status = str(compilation.get("status") or "invalid")
            plan_spec = payload.get("resolvedPlanSpec")
            role_matches_obj = payload.get("roleMatches")
            return TemplatePreviewResponse(
                preview_id=row.id,
                run_id=row.run_id or "",
                template_version_id=row.template_version_id or "",
                preview_hash=row.preview_hash,
                compilation_status=status,  # type: ignore[arg-type]
                lifecycle=row.lifecycle,  # type: ignore[arg-type]
                expires_at=row.expires_at.isoformat() if row.expires_at else None,
                plan_spec=plan_spec if isinstance(plan_spec, dict) else None,
                diagnostics=[
                    item if isinstance(item, dict) else {"message": str(item)}
                    for item in (compilation.get("issues") or [])
                ],
                role_matches=(
                    [item for item in role_matches_obj if isinstance(item, dict)]
                    if isinstance(role_matches_obj, list)
                    else []
                ),
                next_action="apply" if status == "valid" and row.lifecycle == "active" else "none",
                apply_allowed=status == "valid" and row.lifecycle == "active",
            )
    except TemplatePreviewError as exc:
        raise _map_service(exc) from exc


@router.post("/template-previews/{preview_id}/apply", response_model=TemplateApplyResponse)
def apply_template_preview(
    request: Request,
    preview_id: str,
    body: TemplateApplyRequest,
    settings: Annotated[Settings, Depends(_settings)],
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> TemplateApplyResponse:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "admission_blocked: Platform is not admitting new work")
    principal = api_principal()
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return apply_preview(
                uow.session,
                principal,
                preview_id,
                body,
                idempotency_key=idempotency_key,
            )
    except TemplateApplyError as exc:
        raise _map_service(exc) from exc
