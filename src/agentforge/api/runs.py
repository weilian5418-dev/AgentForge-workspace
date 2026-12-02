"""Run create / plan propose / revise / assign / decide API (D08)."""

from __future__ import annotations

from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy import select
from starlette.exceptions import HTTPException

from agentforge.contracts.agents import RoleAssignmentsPutRequest, RoleAssignmentsResponse
from agentforge.contracts.common import PageInfo
from agentforge.contracts.plans import (
    PlanDecisionRequest,
    PlanProposalRequest,
    PlanResponse,
    PlanRevisionRequest,
)
from agentforge.contracts.runs import (
    RunAcceptedResponse,
    RunCreateRequest,
    RunListResponse,
    RunSnapshotResponse,
    RunSummary,
)
from agentforge.contracts.snapshots import RunSnapshot
from agentforge.core.config import Settings
from agentforge.planning.executor import propose_plan as execute_proposal
from agentforge.planning.service import PlanningError, PlanningService
from agentforge.queries.authorization import api_principal
from agentforge.queries.snapshots import SnapshotError, load_run_snapshot
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.database import create_database_engine
from agentforge.storage.models import (
    AgentInstallationRow,
    AgentProductRow,
    AgentProfileRow,
    RoleAssignmentRow,
    Run,
)
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1", tags=["runs"])

_RUN_STATUS_LABELS = {
    "preparing": "准备中",
    "planning": "规划中",
    "awaiting_confirmation": "等待确认",
    "queued": "排队中",
    "running": "执行中",
    "waiting": "等待处理",
    "paused": "已暂停",
    "completed": "已完成",
    "succeeded": "已完成",
    "awaiting_acceptance": "等待验收",
    "blocked": "已阻塞",
    "failed": "执行失败",
    "canceled": "已取消",
    "cancelled": "已取消",
}


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _require_engine(request: Request, settings: Settings) -> Any:
    engine = getattr(request.app.state, "database", None) or create_database_engine(settings)
    if engine is None:
        raise HTTPException(503, "database_unavailable: Database is not configured")
    return engine


def _map_error(exc: PlanningError) -> HTTPException:
    status = {
        "project_not_found": 404,
        "run_not_found": 404,
        "plan_not_found": 404,
        "confirmation_not_found": 404,
        "grant_revoked": 403,
        "grant_inactive": 403,
        "directory_replaced": 409,
        "status_version_conflict": 409,
        "plan_version_conflict": 409,
        "decision_conflict": 409,
        "confirmation_scope_mismatch": 409,
        "confirmation_not_pending": 409,
        "plan_already_approved": 409,
        "invalid_state": 409,
    }.get(exc.code, 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


def _map_snapshot_error(exc: SnapshotError) -> HTTPException:
    status = {
        "run_not_found": 404,
        "project_not_found": 404,
        "unauthorized": 401,
        "forbidden": 403,
        "snapshot_stale": 409,
        "storage_integrity": 500,
    }.get(exc.code, 400)
    return HTTPException(status, f"{exc.code}: {exc.message}")


@router.post("/runs", response_model=RunAcceptedResponse)
def create_run(
    request: Request,
    body: RunCreateRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> RunAcceptedResponse:
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "admission_blocked: Platform is not admitting new work")
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return PlanningService(uow.session).create_run(body)
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.get("/runs", response_model=RunListResponse)
def list_runs(
    request: Request,
    settings: Annotated[Settings, Depends(_settings)],
    limit: Annotated[int, Query(ge=1, le=100)] = 50,
    cursor: Annotated[str | None, Query()] = None,
    project_id: Annotated[str | None, Query(alias="projectId")] = None,
    status: Annotated[str | None, Query()] = None,
) -> RunListResponse:
    """Newest-first run history for the local authenticated principal."""
    engine = _require_engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        query = select(Run).order_by(Run.updated_at.desc(), Run.id.desc())
        if project_id:
            query = query.where(Run.project_id == project_id)
        if status:
            query = query.where(Run.status == status)
        if cursor:
            anchor = uow.session.get(Run, cursor)
            if anchor is None:
                raise HTTPException(400, "invalid_cursor: List cursor is not a known run")
            query = query.where(
                (Run.updated_at < anchor.updated_at)
                | ((Run.updated_at == anchor.updated_at) & (Run.id < anchor.id))
            )
        rows = list(uow.session.scalars(query.limit(limit + 1)).all())
        page = rows[:limit]
        # Cursor must be the last *returned* item; using the peek row skips it
        # on the next page because the query is strict `< cursor`.
        next_cursor = page[-1].id if len(rows) > limit and page else None

        # Resolve the current assignment's product names in one bounded batch
        # so the task list can show real executor labels without N+1 queries.
        run_ids = [row.id for row in page]
        assignments = (
            list(
                uow.session.scalars(
                    select(RoleAssignmentRow).where(RoleAssignmentRow.run_id.in_(run_ids))
                ).all()
            )
            if run_ids
            else []
        )
        profile_ids = {item.agent_profile_id for item in assignments}
        profiles = (
            {
                item.id: item
                for item in uow.session.scalars(
                    select(AgentProfileRow).where(AgentProfileRow.id.in_(profile_ids))
                ).all()
            }
            if profile_ids
            else {}
        )
        installation_ids = {item.installation_id for item in profiles.values()}
        installations = (
            {
                item.id: item
                for item in uow.session.scalars(
                    select(AgentInstallationRow).where(
                        AgentInstallationRow.id.in_(installation_ids)
                    )
                ).all()
            }
            if installation_ids
            else {}
        )
        product_ids = {item.product_id for item in installations.values()}
        products = (
            {
                item.id: item.name
                for item in uow.session.scalars(
                    select(AgentProductRow).where(AgentProductRow.id.in_(product_ids))
                ).all()
            }
            if product_ids
            else {}
        )
        harnesses_by_run: dict[str, list[str]] = {}
        for assignment in assignments:
            profile = profiles.get(assignment.agent_profile_id)
            installation = installations.get(profile.installation_id) if profile else None
            name = products.get(installation.product_id) if installation else None
            if name:
                values = harnesses_by_run.setdefault(assignment.run_id, [])
                if name not in values:
                    values.append(name)
        items = [
            RunSummary(
                id=row.id,
                project_id=row.project_id,
                goal=row.goal,
                status=row.status,  # type: ignore[arg-type]
                status_label=_RUN_STATUS_LABELS.get(row.status, row.status),
                harnesses=harnesses_by_run.get(row.id, []),
                status_version=row.status_version,
                plan_version=row.plan_version,
                created_at=row.created_at,
                updated_at=row.updated_at,
            )
            for row in page
        ]
        return RunListResponse(
            items=items,
            page=PageInfo(next_cursor=next_cursor, limit=limit),
            next_cursor=next_cursor,
        )


@router.get("/runs/{run_id}", response_model=RunSnapshotResponse)
def get_run(
    request: Request,
    run_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> RunSnapshotResponse:
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return PlanningService(uow.session).get_run(run_id)
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.get("/runs/{run_id}/snapshot", response_model=RunSnapshot)
def get_run_snapshot(
    request: Request,
    run_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> RunSnapshot:
    """Consistent bounded snapshot (REPEATABLE READ) for SSE bootstrap / UI."""
    engine = _require_engine(request, settings)
    try:
        return load_run_snapshot(
            engine,
            settings,
            principal=api_principal(),
            run_id=run_id,
        )
    except SnapshotError as exc:
        raise _map_snapshot_error(exc) from exc


@router.post("/runs/{run_id}/plan-proposals", response_model=PlanResponse)
def propose_plan(
    request: Request,
    run_id: str,
    body: PlanProposalRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> PlanResponse:
    engine = _require_engine(request, settings)
    try:
        return PlanResponse.model_validate(execute_proposal(engine, settings, run_id, body))
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.get("/runs/{run_id}/plan", response_model=PlanResponse)
def get_plan(
    request: Request,
    run_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> PlanResponse:
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return PlanningService(uow.session).get_plan(run_id)
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/plan-revisions", response_model=PlanResponse)
def revise_plan(
    request: Request,
    run_id: str,
    body: PlanRevisionRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> PlanResponse:
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return PlanningService(uow.session).revise(run_id, body)
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.put("/runs/{run_id}/assignments", response_model=RoleAssignmentsResponse)
def put_assignments(
    request: Request,
    run_id: str,
    body: RoleAssignmentsPutRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> RoleAssignmentsResponse:
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            items = PlanningService(uow.session).put_assignments(
                run_id,
                plan_version=body.plan_version,
                items=list(body.assignments),
            )
            run = PlanningService(uow.session).get_run(run_id)
            return RoleAssignmentsResponse(
                run_id=run_id,
                plan_version=body.plan_version,
                assignment_version=run.assignment_version or 1,
                items=items,
            )
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/plan-decisions", response_model=PlanResponse)
def decide_plan(
    request: Request,
    run_id: str,
    body: PlanDecisionRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> PlanResponse:
    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            return PlanningService(uow.session).decide(run_id, body, actor="api")
    except PlanningError as exc:
        raise _map_error(exc) from exc


@router.post("/runs/{run_id}/workspaces/prepare")
def prepare_run_workspaces(
    request: Request,
    run_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    """Prepare one active git worktree per plan role so execution can bind workspaces."""
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "admission_blocked: Platform is not admitting new work")
    from agentforge.artifacts.store import ArtifactStore
    from agentforge.contracts.git_workspaces import PrepareWorktreeRequest
    from agentforge.contracts.plans import PlanSpec
    from agentforge.git.service import GitWorkspaceError, GitWorkspaceService
    from agentforge.storage.models import DirectoryGrantRow, GitWorkspaceRow, Plan, Project

    engine = _require_engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            run = uow.session.get(Run, run_id)
            if run is None:
                raise HTTPException(404, "run_not_found: Run not found")
            if run.plan_version is None:
                raise HTTPException(409, "plan_missing: Run has no plan version")
            project = uow.session.get(Project, run.project_id)
            if project is None or not project.current_baseline_id:
                raise HTTPException(409, "baseline_missing: Project baseline is required")
            grant = uow.session.get(DirectoryGrantRow, project.directory_grant_id)
            if grant is None or grant.status != "active":
                raise HTTPException(403, "grant_inactive: Directory grant is not active")
            plan_row = uow.session.get(Plan, {"run_id": run_id, "version": run.plan_version})
            if plan_row is None or plan_row.spec_json is None:
                raise HTTPException(404, "plan_not_found: Plan revision not found")
            spec = PlanSpec.model_validate(plan_row.spec_json)
            store = ArtifactStore(settings.state_dir / "artifact_store")
            service = GitWorkspaceService(uow.session, store, settings.state_dir)
            prepared: list[dict[str, Any]] = []
            for role in spec.roles:
                existing = list(
                    uow.session.scalars(
                        select(GitWorkspaceRow).where(
                            GitWorkspaceRow.project_id == project.id,
                            GitWorkspaceRow.baseline_id == project.current_baseline_id,
                            GitWorkspaceRow.role_id == role.role_id,
                            GitWorkspaceRow.status == "active",
                        )
                    ).all()
                )
                if len(existing) == 1:
                    row = existing[0]
                    prepared.append(
                        {
                            "roleId": role.role_id,
                            "workspaceId": row.id,
                            "status": row.status,
                            "worktreePath": row.worktree_path,
                            "reused": True,
                        }
                    )
                    continue
                if len(existing) > 1:
                    raise HTTPException(
                        409,
                        f"workspace_ambiguous: Multiple active workspaces for role {role.role_id}",
                    )
                view = service.prepare_worktree(
                    PrepareWorktreeRequest(
                        project_id=project.id,
                        baseline_id=project.current_baseline_id,
                        strategy="commit_only",
                        source_root=project.root_path,
                        directory_identity=grant.directory_identity,
                        role_id=role.role_id,
                    )
                )
                prepared.append(
                    {
                        "roleId": role.role_id,
                        "workspaceId": view.workspace_id,
                        "status": view.status,
                        "worktreePath": view.worktree_path,
                        "reused": False,
                    }
                )
            return {"runId": run_id, "items": prepared}
    except GitWorkspaceError as exc:
        raise HTTPException(400, f"{exc.code}: {exc.message}") from exc
