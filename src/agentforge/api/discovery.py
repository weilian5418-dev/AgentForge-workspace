"""Agent product discovery / registration / validation API (D03)."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from starlette.exceptions import HTTPException

from agentforge.contracts.agents import (
    AgentProfile,
    AgentProfileListResponse,
    AgentProfileSummary,
    DiscoveredInstallationView,
    DiscoveryRunRequest,
    DiscoveryRunResponse,
    ManualInstallationRegisterRequest,
    ProfileCreateRequest,
    ProfileUpdateRequest,
    ProfileValidateResponse,
)
from agentforge.contracts.snapshots import AgentSummaryResponse
from agentforge.core.config import Settings
from agentforge.discovery.profile_ui import read_profile_ui, write_profile_ui
from agentforge.discovery.registry import (
    DiscoveryRegistryError,
    create_profile,
    register_installation,
)
from agentforge.discovery.service import AgentDiscoveryService, DiscoveredInstallation
from agentforge.queries.agents import build_agent_summary
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.models import AgentInstallationRow, AgentProfileRow
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1", tags=["discovery"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _engine(request: Request, settings: Settings) -> Any:
    if settings.database_url is None or request.app.state.database is None:
        raise HTTPException(503, "Database is not configured")
    return request.app.state.database


def _map(exc: DiscoveryRegistryError) -> HTTPException:
    status = {
        "installation_not_found": 404,
        "adapter_not_found": 404,
        "inspect_failed": 400,
    }.get(exc.code, 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


@router.get("/agents/summary", response_model=AgentSummaryResponse)
def agents_summary(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    environment_id: Annotated[str, Query(alias="environmentId")] = "local",
    run_id: Annotated[str | None, Query(alias="runId")] = None,
    required_capabilities: Annotated[list[str] | None, Query(alias="requiredCapability")] = None,
) -> AgentSummaryResponse:
    """Inventory counts with inventoryRevision — independent of Run.sequence."""
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        return build_agent_summary(
            uow.session,
            environment_id=environment_id,
            run_id=run_id,
            required_capabilities=required_capabilities,
        )


@router.post("/agent-products/discover", response_model=DiscoveryRunResponse)
def discover_products(
    request: Request,
    body: DiscoveryRunRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> DiscoveryRunResponse:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    service = AgentDiscoveryService()
    found = service.discover(
        environments=list(body.environments),
        adapter_ids=list(body.adapter_ids) if body.adapter_ids else None,
    )
    views: list[DiscoveredInstallationView] = []
    if body.persist:
        engine = _engine(request, settings)
        with unit_of_work_connection(engine) as uow:
            for item in found:
                inst = register_installation(uow.session, item)
                views.append(
                    DiscoveredInstallationView(
                        product_id=item.product_id,
                        product_version=item.product_version,
                        environment_id=item.environment_id,
                        location_ref=item.location_ref,
                        auth_status=item.auth_status,  # type: ignore[arg-type]
                        adapter_id=item.adapter_id,
                        notes=item.notes,
                        installation_id=inst.installation_id,
                    )
                )
    else:
        for item in found:
            views.append(
                DiscoveredInstallationView(
                    product_id=item.product_id,
                    product_version=item.product_version,
                    environment_id=item.environment_id,
                    location_ref=item.location_ref,
                    auth_status=item.auth_status,  # type: ignore[arg-type]
                    adapter_id=item.adapter_id,
                    notes=item.notes,
                )
            )
    return DiscoveryRunResponse(items=views)


@router.post("/agent-installations", response_model=DiscoveredInstallationView)
def register_manual_installation(
    request: Request,
    body: ManualInstallationRegisterRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> DiscoveredInstallationView:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    engine = _engine(request, settings)
    item = DiscoveredInstallation(
        product_id=body.product_id,
        product_version=body.product_version,
        environment_id=body.environment_id,
        location_ref=body.location_ref,
        auth_status=body.auth_status,
        adapter_id=body.adapter_id,
        notes=["manual_registration"],
    )
    with unit_of_work_connection(engine) as uow:
        inst = register_installation(uow.session, item)
    return DiscoveredInstallationView(
        product_id=item.product_id,
        product_version=item.product_version,
        environment_id=item.environment_id,
        location_ref=item.location_ref,
        auth_status=item.auth_status,  # type: ignore[arg-type]
        adapter_id=item.adapter_id,
        notes=item.notes,
        installation_id=inst.installation_id,
    )


@router.post("/agent-profiles", response_model=ProfileValidateResponse)
def create_and_validate_profile(
    request: Request,
    body: ProfileCreateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> ProfileValidateResponse:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    engine = _engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            profile, check = create_profile(
                uow.session,
                installation_id=body.installation_id,
                adapter_id=body.adapter_id,
            )
            return ProfileValidateResponse(
                profile=profile,
                capability_check=check,
                access_level=profile.access_level,
            )
    except DiscoveryRegistryError as exc:
        raise _map(exc) from exc


@router.get("/agent-profiles", response_model=AgentProfileListResponse)
def list_agent_profiles(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query()] = None,
) -> AgentProfileListResponse:
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        query = select(AgentProfileRow).order_by(
            AgentProfileRow.created_at.desc(), AgentProfileRow.id.desc()
        )
        if cursor:
            query = query.where(AgentProfileRow.id < cursor)
        rows = list(uow.session.scalars(query.limit(limit + 1)).all())
        items = [
            AgentProfileSummary(
                profile_id=row.id,
                installation_id=row.installation_id,
                adapter_id=row.adapter_id,
                adapter_version=row.adapter_version,
                config_version=row.config_version,
                auth_status=row.auth_status,  # type: ignore[arg-type]
                access_level=row.access_level,  # type: ignore[arg-type]
                last_validation_id=row.last_validation_id,
                created_at=row.created_at,
            )
            for row in rows[:limit]
        ]
        next_cursor = rows[limit].id if len(rows) > limit else None
        return AgentProfileListResponse(items=items, next_cursor=next_cursor, limit=limit)


@router.get("/agent-profiles/{profile_id}", response_model=AgentProfile)
def get_agent_profile(
    request: Request,
    profile_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> AgentProfile:
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        row = uow.session.get(AgentProfileRow, profile_id)
        if row is None:
            raise HTTPException(404, "profile_not_found: Agent profile not found")
        installation = uow.session.get(AgentInstallationRow, row.installation_id)
        ui = read_profile_ui(settings.state_dir, profile_id)
        label = str(ui.get("label") or row.adapter_id)
        concurrency = ui.get("concurrency")
        timeout = ui.get("timeout")
        return AgentProfile(
            profile_id=row.id,
            id=row.id,
            name=label,
            installation_id=row.installation_id,
            adapter_id=row.adapter_id,
            adapter_version=row.adapter_version,
            config_version=row.config_version,
            config_hash=row.config_hash,
            auth_status=row.auth_status,  # type: ignore[arg-type]
            access_level=row.access_level,  # type: ignore[arg-type]
            last_validation_id=row.last_validation_id,
            secret_ref=None,
            environment_id=installation.environment_id if installation else None,
            concurrency=str(concurrency) if concurrency is not None else None,
            timeout=str(timeout) if timeout is not None else None,
        )


@router.patch("/agent-profiles/{profile_id}", response_model=AgentProfile)
def update_agent_profile(
    request: Request,
    profile_id: str,
    body: ProfileUpdateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> AgentProfile:
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        row = uow.session.get(AgentProfileRow, profile_id)
        if row is None:
            raise HTTPException(404, "profile_not_found: Agent profile not found")
        write_profile_ui(
            settings.state_dir,
            profile_id,
            {
                "label": body.label,
                "concurrency": body.concurrency,
                "timeout": body.timeout,
            },
        )
    return get_agent_profile(request, profile_id, settings)
