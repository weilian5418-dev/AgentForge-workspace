"""Retrieval API — ledger-backed principal/scope; unified secure slice reads (R01/R02)."""

from __future__ import annotations

from typing import Any, cast

from fastapi import APIRouter, Request
from pydantic import Field
from sqlalchemy import Engine
from starlette.exceptions import HTTPException

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, ShortText
from agentforge.contracts.retrieval import (
    ContextPack,
    CoverageSummary,
    RetrievalSearchRequest,
    SearchResult,
    SummaryCard,
)
from agentforge.core.config import Settings
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.retrieval.actors import RetrievalActorError, resolve_actor
from agentforge.retrieval.audit import build_query_audit, coverage_view
from agentforge.retrieval.budgets import ContextBudget
from agentforge.retrieval.contexts import ContextPackError, PackCandidate, build_context_pack
from agentforge.retrieval.ledger_auth import (
    LedgerAuthError,
    require_project,
    require_run,
    resolve_recipient_from_ledger,
    resolve_scope_from_ledger,
)
from agentforge.retrieval.slices import SliceError, read_slice, resolve_slice_ref
from agentforge.retrieval.summaries import SummaryError, build_extractive_from_pack_result
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1/retrieval", tags=["retrieval"])


class ActorBindingInput(ApiInputModel):
    actor_kind: ShortText = "user"
    principal_id: OpaqueId
    project_id: OpaqueId
    run_id: OpaqueId | None = None
    instance_id: OpaqueId | None = None
    session_id: OpaqueId | None = None
    attempt_id: OpaqueId | None = None
    assignment_version: int | None = Field(default=None, ge=1, strict=True)
    execution_generation: int | None = Field(default=None, ge=1, strict=True)
    grant_version: int | None = Field(default=None, ge=1, strict=True)


class ScopeInput(ApiInputModel):
    scopes: list[dict[str, Any]] = Field(min_length=1, max_length=256)
    allowed_source_snapshot_ids: list[OpaqueId] = Field(min_length=1, max_length=64)


class SearchIntentRequest(ApiInputModel):
    project_id: OpaqueId
    run_id: OpaqueId
    scope: ScopeInput
    request: dict[str, Any]


class PackBuildRequest(ApiInputModel):
    project_id: OpaqueId
    recipient: ActorBindingInput
    builder_scope: ScopeInput
    recipient_scope: ScopeInput
    run_id: OpaqueId
    objective: ShortText = "task"
    slice_refs: list[OpaqueId] = Field(min_length=1, max_length=64)
    candidate_priorities: dict[str, ShortText] = Field(default_factory=dict)
    max_pack_bytes: int = Field(default=65536, ge=512, le=131072, strict=True)
    # Current source binding — required for currentTaskConsumable pack members (R01).
    current_binding_hashes: dict[str, ShortText] = Field(default_factory=dict)


class PackBuildResponse(ContractModel):
    status: ShortText
    reason_code: ShortText | None = None
    pack: ContextPack | None = None
    summary: SummaryCard | None = None


class SliceReadRequest(ApiInputModel):
    project_id: OpaqueId
    run_id: OpaqueId
    scope: ScopeInput
    slice_ref: OpaqueId
    max_bytes: int = Field(default=8192, ge=64, le=32768, strict=True)
    current_binding_hash: ShortText | None = None


class CoverageQueryRequest(ApiInputModel):
    project_id: OpaqueId
    run_id: OpaqueId
    scope: ScopeInput
    source_snapshot_id: OpaqueId
    generation_id: OpaqueId | None = None


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _engine(request: Request, settings: Settings) -> Engine:
    if settings.database_url is None or getattr(request.app.state, "database", None) is None:
        raise HTTPException(status_code=503, detail="Database is not configured")
    return cast(Engine, request.app.state.database)


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(status_code=401, detail="Authentication required")
    return cast(AuthenticatedPrincipal, principal)


def _store(settings: Settings) -> ArtifactStore:
    return ArtifactStore(settings.state_dir / "artifact_store")


def _http_ledger(exc: LedgerAuthError) -> HTTPException:
    status = 404 if exc.code.endswith("not_found") else 403
    return HTTPException(status_code=status, detail=f"{exc.code}: {exc.message}")


def _builder_from_auth(request: Request, session: Any, project_id: str, run_id: str) -> Any:
    principal = _principal(request)
    try:
        require_project(session, project_id)
        require_run(session, run_id=run_id, project_id=project_id)
        return resolve_actor(
            actor_kind="user",
            principal_id=principal.credential_id,
            project_id=project_id,
            run_id=run_id,
        )
    except LedgerAuthError as exc:
        raise _http_ledger(exc) from exc
    except RetrievalActorError as exc:
        raise HTTPException(status_code=403, detail=f"{exc.code}: {exc.message}") from exc


@router.post("/search")
def search_intent(body: SearchIntentRequest, request: Request) -> dict[str, Any]:
    """Search against a ready generation when present; otherwise INDEX_NOT_READY (R03)."""
    from pathlib import Path

    from sqlalchemy import select

    from agentforge.retrieval.indexer import load_materialized_files_for_generation
    from agentforge.retrieval.queries import (
        MaterializedFile,
        QueryError,
        run_authorized_literal_search,
        search_paths,
    )
    from agentforge.storage.models import IndexRetrievalFileRow, RetrievalGenerationRow

    settings = _settings(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(status_code=503, detail="draining")
    engine = _engine(request, settings)
    try:
        search_req = RetrievalSearchRequest.model_validate(body.request)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(status_code=400, detail=f"invalid_request: {exc}") from exc

    with unit_of_work_connection(engine) as uow:
        builder = _builder_from_auth(request, uow.session, body.project_id, body.run_id)
        try:
            scope = resolve_scope_from_ledger(
                uow.session,
                actor=builder,
                requested_scopes=body.scope.scopes,
                allowed_source_snapshot_ids=list(body.scope.allowed_source_snapshot_ids),
                run_id=body.run_id,
            )
        except LedgerAuthError as exc:
            raise _http_ledger(exc) from exc
        if search_req.source_snapshot_id not in scope.allowed_source_snapshot_ids:
            raise HTTPException(status_code=403, detail="SOURCE_NOT_ACCESSIBLE")
        generation = uow.session.scalars(
            select(RetrievalGenerationRow)
            .where(
                RetrievalGenerationRow.source_id == search_req.source_snapshot_id,
                RetrievalGenerationRow.status == "ready",
            )
            .order_by(RetrievalGenerationRow.created_at.desc())
            .limit(1)
        ).first()
        if generation is None:
            result = SearchResult(
                source_snapshot_id=search_req.source_snapshot_id,
                generation_id=None,
                query_profile_version="literal-rg-v1",
                mode=search_req.mode,
                hits=[],
                coverage=CoverageSummary(
                    quality="unavailable",
                    reason_code="INDEX_NOT_READY",
                    evidence_status="not_run",
                ),
                authorized_hit_count=0,
            )
            result_code = "index_not_ready"
            status = "INDEX_NOT_READY"
        else:
            try:
                if search_req.mode == "path":
                    file_rows = uow.session.scalars(
                        select(IndexRetrievalFileRow).where(
                            IndexRetrievalFileRow.generation_id == generation.id,
                            IndexRetrievalFileRow.status == "indexed",
                        )
                    ).all()
                    entries = [
                        MaterializedFile(
                            file_id=row.file_id,
                            relative_path=row.path,
                            content_hash=row.extracted_hash or row.raw_hash,
                            internal_path=Path("."),
                        )
                        for row in file_rows
                    ]
                    result = search_paths(
                        scope=scope,
                        files=entries,
                        query=search_req.query,
                        limit=search_req.limit,
                    )
                    result = result.model_copy(update={"generation_id": generation.id})
                    result_code = "ok"
                    status = "ready"
                else:
                    files = load_materialized_files_for_generation(
                        uow.session,
                        generation_id=generation.id,
                        materialization_ref=generation.materialization_ref,
                    )
                    if not files:
                        result = SearchResult(
                            source_snapshot_id=search_req.source_snapshot_id,
                            generation_id=generation.id,
                            query_profile_version="literal-rg-v1",
                            mode=search_req.mode,
                            hits=[],
                            coverage=CoverageSummary(
                                quality="unavailable",
                                reason_code="MATERIALIZATION_MISSING",
                                evidence_status="not_run",
                            ),
                            authorized_hit_count=0,
                        )
                        result_code = "materialization_missing"
                        status = "MATERIALIZATION_MISSING"
                    else:
                        result = run_authorized_literal_search(
                            scope=scope,
                            request=search_req,
                            files=files,
                        )
                        result = result.model_copy(update={"generation_id": generation.id})
                        result_code = "ok"
                        status = "ready"
            except QueryError as exc:
                raise HTTPException(status_code=400, detail=f"{exc.code}: {exc.message}") from exc

    audit = build_query_audit(
        operation="search",
        actor_kind=builder.actor_kind,
        principal_id=builder.principal_id,
        project_id=builder.project_id,
        source_snapshot_id=search_req.source_snapshot_id,
        mode=search_req.mode,
        query=search_req.query,
        result_code=result_code,
    )
    payload = result.model_dump(by_alias=True)
    payload["audit"] = audit.as_dict()
    payload["status"] = status
    return payload


@router.post("/context-packs")
def build_pack_intent(body: PackBuildRequest, request: Request) -> PackBuildResponse:
    settings = _settings(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(status_code=503, detail="draining")
    engine = _engine(request, settings)
    store = _store(settings)
    with unit_of_work_connection(engine) as uow:
        builder = _builder_from_auth(request, uow.session, body.project_id, body.run_id)
        try:
            recipient = resolve_recipient_from_ledger(
                uow.session,
                project_id=body.project_id,
                actor_kind=str(body.recipient.actor_kind),
                principal_id=body.recipient.principal_id,
                run_id=body.recipient.run_id or body.run_id,
                instance_id=body.recipient.instance_id,
                session_id=body.recipient.session_id,
                attempt_id=body.recipient.attempt_id,
                assignment_version=body.recipient.assignment_version,
                execution_generation=body.recipient.execution_generation,
                grant_version=body.recipient.grant_version,
            )
            builder_scope = resolve_scope_from_ledger(
                uow.session,
                actor=builder,
                requested_scopes=body.builder_scope.scopes,
                allowed_source_snapshot_ids=list(body.builder_scope.allowed_source_snapshot_ids),
                run_id=body.run_id,
            )
            recipient_scope = resolve_scope_from_ledger(
                uow.session,
                actor=recipient,
                requested_scopes=body.recipient_scope.scopes,
                allowed_source_snapshot_ids=list(body.recipient_scope.allowed_source_snapshot_ids),
                run_id=body.run_id,
            )
        except LedgerAuthError as exc:
            raise _http_ledger(exc) from exc

        candidates: list[PackCandidate] = []
        for ref in body.slice_refs:
            try:
                descriptor = resolve_slice_ref(ref, store=store)
            except SliceError as exc:
                raise HTTPException(status_code=403, detail=f"{exc.code}: {exc.message}") from exc
            binding = body.current_binding_hashes.get(ref) or body.current_binding_hashes.get(
                descriptor.source_snapshot_id
            )
            try:
                # Unified secure read — never store.get_bytes + empty-range expand (R02).
                read = read_slice(
                    scope=builder_scope,
                    slice_ref=ref,
                    store=store,
                    requested_limit=min(body.max_pack_bytes, 32768),
                    current_binding_hash=binding,
                )
            except SliceError as exc:
                if exc.code in {
                    "range_empty",
                    "path_locator_only",
                    "secret_policy_denied",
                    "stale_for_current_binding",
                }:
                    raise HTTPException(
                        status_code=403, detail=f"{exc.code}: {exc.message}"
                    ) from exc
                raise HTTPException(status_code=403, detail=f"{exc.code}: {exc.message}") from exc
            if not read.current_task_consumable:
                raise HTTPException(
                    status_code=403,
                    detail="slice_not_current: current binding required for pack membership",
                )
            if read.slice.text is None:
                raise HTTPException(status_code=403, detail="slice_text_unavailable")
            priority = str(body.candidate_priorities.get(ref) or "normal")
            candidates.append(
                PackCandidate(
                    slice_ref=ref,
                    content_hash=descriptor.content_hash,
                    relative_path=descriptor.relative_path,
                    text=read.slice.text,
                    reason="issued_slice",
                    priority=priority,
                    source_snapshot_id=descriptor.source_snapshot_id,
                )
            )

        try:
            result = build_context_pack(
                builder_scope=builder_scope,
                recipient=recipient,
                recipient_scope=recipient_scope,
                run_id=body.run_id,
                candidates=candidates,
                objective=body.objective,
                budget=ContextBudget(max_pack_bytes=body.max_pack_bytes),
                session=uow.session,
                store=store,
            )
        except ContextPackError as exc:
            raise HTTPException(status_code=403, detail=f"{exc.code}: {exc.message}") from exc

        summary = None
        if result.pack is not None:
            try:
                summary = build_extractive_from_pack_result(result)
            except SummaryError:
                summary = None
        return PackBuildResponse(
            status=result.status,
            reason_code=result.reason_code,
            pack=result.pack,
            summary=summary,
        )


@router.post("/slices/read")
def slice_read_intent(body: SliceReadRequest, request: Request) -> dict[str, Any]:
    settings = _settings(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(status_code=503, detail="draining")
    engine = _engine(request, settings)
    store = _store(settings)
    with unit_of_work_connection(engine) as uow:
        actor = _builder_from_auth(request, uow.session, body.project_id, body.run_id)
        try:
            scope = resolve_scope_from_ledger(
                uow.session,
                actor=actor,
                requested_scopes=body.scope.scopes,
                allowed_source_snapshot_ids=list(body.scope.allowed_source_snapshot_ids),
                run_id=body.run_id,
            )
        except LedgerAuthError as exc:
            raise _http_ledger(exc) from exc
        try:
            result = read_slice(
                scope=scope,
                slice_ref=body.slice_ref,
                store=store,
                requested_limit=body.max_bytes,
                current_binding_hash=body.current_binding_hash,
            )
        except SliceError as exc:
            raise HTTPException(status_code=403, detail=f"{exc.code}: {exc.message}") from exc
    return {
        "slice": result.slice.model_dump(by_alias=True),
        "truncated": result.truncated,
        "currentTaskConsumable": result.current_task_consumable,
    }


@router.post("/coverage")
def coverage_intent(body: CoverageQueryRequest, request: Request) -> dict[str, Any]:
    """Coverage must come from persisted generation — refuse client-supplied counts."""
    settings = _settings(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(status_code=503, detail="draining")
    engine = _engine(request, settings)
    from sqlalchemy import select

    from agentforge.storage.models import RetrievalGenerationRow

    with unit_of_work_connection(engine) as uow:
        actor = _builder_from_auth(request, uow.session, body.project_id, body.run_id)
        try:
            scope = resolve_scope_from_ledger(
                uow.session,
                actor=actor,
                requested_scopes=body.scope.scopes,
                allowed_source_snapshot_ids=list(body.scope.allowed_source_snapshot_ids),
                run_id=body.run_id,
            )
        except LedgerAuthError as exc:
            raise _http_ledger(exc) from exc
        if body.source_snapshot_id not in scope.allowed_source_snapshot_ids:
            raise HTTPException(status_code=403, detail="SOURCE_NOT_ACCESSIBLE")
        generation = None
        if body.generation_id:
            generation = uow.session.get(RetrievalGenerationRow, body.generation_id)
            if generation is None or generation.source_id != body.source_snapshot_id:
                raise HTTPException(status_code=404, detail="generation_not_found")
        else:
            generation = uow.session.scalars(
                select(RetrievalGenerationRow)
                .where(
                    RetrievalGenerationRow.source_id == body.source_snapshot_id,
                    RetrievalGenerationRow.status == "ready",
                )
                .order_by(RetrievalGenerationRow.created_at.desc())
                .limit(1)
            ).first()
        if generation is None:
            view = coverage_view(
                eligible=0,
                scanned=0,
                indexed=0,
                excluded=0,
                reason_counts={"INDEX_NOT_READY": 1},
            )
            view["sourceSnapshotId"] = body.source_snapshot_id
            view["generationId"] = None
            view["status"] = "INDEX_NOT_READY"
            return view
        # Coverage numbers come from persisted coverage_ref JSON when present.
        eligible = scanned = indexed = excluded = 0
        reason_counts: dict[str, int] = {}
        if generation.coverage_ref:
            try:
                import json

                store = _store(settings)
                if store.has(generation.coverage_ref):
                    cov = json.loads(store.get_bytes(generation.coverage_ref).decode("utf-8"))
                    eligible = int(cov.get("eligible") or 0)
                    scanned = int(cov.get("scanned") or 0)
                    indexed = int(cov.get("indexed") or 0)
                    excluded = int(cov.get("excluded") or 0)
                    reason_counts = dict(cov.get("reasonCounts") or {})
            except Exception:  # noqa: BLE001
                reason_counts = {"coverage_unreadable": 1}
        view = coverage_view(
            eligible=eligible,
            scanned=scanned,
            indexed=indexed,
            excluded=excluded,
            reason_counts=reason_counts or {"ready": 1},
        )
        view["sourceSnapshotId"] = body.source_snapshot_id
        view["generationId"] = generation.id
        view["status"] = generation.status
        return view
