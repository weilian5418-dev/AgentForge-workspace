"""Document artifact intent/query API (D13-13). AuthZ via candidate/project — not store.has (F04)."""

from __future__ import annotations

from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import Engine, select
from starlette.exceptions import HTTPException

from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.base import ApiInputModel, ContractModel
from agentforge.contracts.common import OpaqueId, RelativePath, Sha256Hex, ShortText
from agentforge.contracts.documents import (
    DocumentBundle,
    MarkdownStructureConfig,
    PptxContentConfig,
    PptxPackageConfig,
)
from agentforge.core.config import Settings
from agentforge.document_artifacts.bundle import BundleBuildError, BundleFileInput
from agentforge.document_artifacts.markdown_preview import render_safe_preview
from agentforge.document_artifacts.pptx_generation import (
    SlideDeckSpec,
    generate_pptx,
    readback_verify,
)
from agentforge.document_artifacts.render_profiles import profile_status
from agentforge.document_artifacts.service import DocumentArtifactService
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.runtime.control import admits_new_work, read_admission
from agentforge.storage.models import ArtifactCandidateRow, DocumentBundleRow
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1/documents", tags=["documents"])


class BundleBuildRequest(ApiInputModel):
    project_id: OpaqueId
    run_id: OpaqueId
    entry_candidate_id: OpaqueId
    entry_content_hash: Sha256Hex
    entry_relative_path: RelativePath
    contract_hash: Sha256Hex
    approved_scopes: list[ShortText] = Field(min_length=1, max_length=64)
    files: list[dict[str, Any]] = Field(min_length=1, max_length=5000)


class StructureCheckRequest(ApiInputModel):
    project_id: OpaqueId
    candidate_id: OpaqueId
    content_hash: Sha256Hex
    source_path: RelativePath = "document.md"
    config: dict[str, Any] = Field(default_factory=dict)


class PptxCheckRequest(ApiInputModel):
    project_id: OpaqueId
    candidate_id: OpaqueId
    content_hash: Sha256Hex
    config: dict[str, Any] = Field(default_factory=dict)


class PreviewRequest(ApiInputModel):
    project_id: OpaqueId
    candidate_id: OpaqueId
    content_hash: Sha256Hex
    source_path: RelativePath = "document.md"


class PreviewResponse(ContractModel):
    source_hash: Sha256Hex
    html_hash: Sha256Hex
    sanitizer_version: ShortText
    html: str = Field(max_length=2_000_000)


class GeneratePptxRequest(ApiInputModel):
    deck: dict[str, Any]


class GeneratePptxResponse(ContractModel):
    content_hash: Sha256Hex
    semantic_hash: Sha256Hex
    slide_count: int
    readback_ok: bool = Field(strict=True)


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _engine(request: Request, settings: Settings) -> Engine:
    if settings.database_url is None or request.app.state.database is None:
        raise HTTPException(503, "Database is not configured")
    return cast(Engine, request.app.state.database)


def _store(settings: Settings) -> ArtifactStore:
    return ArtifactStore(Path(settings.state_dir) / "artifact_store")


def _principal(request: Request) -> AuthenticatedPrincipal:
    principal = getattr(request.state, "principal", None)
    if principal is None:
        raise HTTPException(401, "Authentication required")
    return cast(AuthenticatedPrincipal, principal)


def _require_candidate_object(
    session: Any,
    *,
    project_id: str,
    candidate_id: str,
    content_hash: str,
) -> ArtifactCandidateRow:
    """Hash proves integrity only after candidate/project binding is verified (F04)."""
    row = session.get(ArtifactCandidateRow, candidate_id)
    if row is None:
        raise HTTPException(404, "candidate not found")
    if row.project_id != project_id:
        raise HTTPException(403, "candidate project mismatch")
    if row.content_hash != content_hash:
        raise HTTPException(403, "content hash does not match candidate")
    return cast(ArtifactCandidateRow, row)


def _project_owns_hash(session: Any, *, project_id: str, content_hash: str) -> bool:
    row = session.scalars(
        select(ArtifactCandidateRow)
        .where(
            ArtifactCandidateRow.project_id == project_id,
            ArtifactCandidateRow.content_hash == content_hash,
        )
        .limit(1)
    ).first()
    if row is not None:
        return True
    bundle = session.scalars(
        select(DocumentBundleRow)
        .where(
            DocumentBundleRow.project_id == project_id,
            DocumentBundleRow.bundle_hash == content_hash,
        )
        .limit(1)
    ).first()
    return bundle is not None


@router.get("/renderer/status")
def renderer_status() -> dict[str, Any]:
    return profile_status()


@router.post("/bundles", response_model=DocumentBundle)
def build_bundle(
    request: Request,
    body: BundleBuildRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> DocumentBundle:
    _principal(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    store = _store(settings)
    engine = _engine(request, settings)
    files = [
        BundleFileInput(
            relative_path=str(item["relativePath"]),
            content_hash=str(item["contentHash"]),
            media_type=str(item.get("mediaType") or "application/octet-stream"),
            origin_ref=item.get("originRef"),
        )
        for item in body.files
    ]
    with unit_of_work_connection(engine) as uow:
        entry = _require_candidate_object(
            uow.session,
            project_id=body.project_id,
            candidate_id=body.entry_candidate_id,
            content_hash=body.entry_content_hash,
        )
        _ = entry

        def authorize(project_id: str, content_hash: str) -> bool:
            if not store.has(content_hash):
                return False
            return _project_owns_hash(uow.session, project_id=project_id, content_hash=content_hash)

        try:
            return DocumentArtifactService(store).build_bundle(
                project_id=body.project_id,
                run_id=body.run_id,
                entry_candidate_id=body.entry_candidate_id,
                entry_content_hash=body.entry_content_hash,
                entry_relative_path=body.entry_relative_path,
                contract_hash=body.contract_hash,
                approved_scopes=list(body.approved_scopes),
                files=files,
                authorize_object=authorize,
            )
        except BundleBuildError as exc:
            raise HTTPException(400, f"{exc.code}: {exc.message}") from exc


@router.post("/markdown/structure-check")
def markdown_structure_check(
    request: Request,
    body: StructureCheckRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    _principal(request)
    store = _store(settings)
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        _require_candidate_object(
            uow.session,
            project_id=body.project_id,
            candidate_id=body.candidate_id,
            content_hash=body.content_hash,
        )
    if not store.has(body.content_hash):
        raise HTTPException(404, "content object not found")
    try:
        config = MarkdownStructureConfig.model_validate(
            body.config or {"requiredSections": ["概述"]}
        )
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"invalid config: {exc}") from exc
    outcome = DocumentArtifactService(store).check_markdown_structure(
        body.content_hash, config, source_path=body.source_path
    )
    return outcome.model_dump(mode="json", by_alias=True)


@router.post("/markdown/preview", response_model=PreviewResponse)
def markdown_preview(
    request: Request,
    body: PreviewRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> PreviewResponse:
    _principal(request)
    store = _store(settings)
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        _require_candidate_object(
            uow.session,
            project_id=body.project_id,
            candidate_id=body.candidate_id,
            content_hash=body.content_hash,
        )
    if not store.has(body.content_hash):
        raise HTTPException(404, "content object not found")
    preview = render_safe_preview(store.get_bytes(body.content_hash), source_path=body.source_path)
    return PreviewResponse(
        source_hash=preview.source_hash,
        html_hash=preview.html_hash,
        sanitizer_version=preview.sanitizer_version,
        html=preview.html,
    )


@router.post("/pptx/package-check")
def pptx_package_check(
    request: Request,
    body: PptxCheckRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    _principal(request)
    store = _store(settings)
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        _require_candidate_object(
            uow.session,
            project_id=body.project_id,
            candidate_id=body.candidate_id,
            content_hash=body.content_hash,
        )
    if not store.has(body.content_hash):
        raise HTTPException(404, "content object not found")
    config = PptxPackageConfig.model_validate(body.config or {})
    outcome = DocumentArtifactService(store).check_pptx_package(body.content_hash, config)
    return outcome.model_dump(mode="json", by_alias=True)


@router.post("/pptx/content-check")
def pptx_content_check(
    request: Request,
    body: PptxCheckRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> dict[str, Any]:
    _principal(request)
    store = _store(settings)
    engine = _engine(request, settings)
    with unit_of_work_connection(engine) as uow:
        _require_candidate_object(
            uow.session,
            project_id=body.project_id,
            candidate_id=body.candidate_id,
            content_hash=body.content_hash,
        )
    if not store.has(body.content_hash):
        raise HTTPException(404, "content object not found")
    config = PptxContentConfig.model_validate(body.config or {})
    outcome = DocumentArtifactService(store).check_pptx_content(body.content_hash, config)
    return outcome.model_dump(mode="json", by_alias=True)


@router.post("/pptx/generate", response_model=GeneratePptxResponse)
def pptx_generate(
    request: Request,
    body: GeneratePptxRequest,
    settings: Annotated[Settings, Depends(_settings)],
) -> GeneratePptxResponse:
    _principal(request)
    if not admits_new_work(read_admission(settings)):
        raise HTTPException(503, "Admission does not accept new work")
    store = _store(settings)
    try:
        spec = SlideDeckSpec.model_validate(body.deck)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(400, f"invalid deck: {exc}") from exc
    data, meta = generate_pptx(spec)
    content_hash = store.put_bytes(data)
    readback = readback_verify(data, spec)
    try:
        engine = _engine(request, settings)
        with unit_of_work_connection(engine) as uow:
            from agentforge.artifacts.service import ArtifactService

            ArtifactService(uow.session, store)._upsert_content_object(  # noqa: SLF001
                content_hash, size=len(data), protect_hours=24
            )
    except HTTPException:
        pass
    return GeneratePptxResponse(
        content_hash=content_hash,
        semantic_hash=meta.semantic_hash,
        slide_count=meta.slide_count,
        readback_ok=bool(readback.get("titlesMatch") and readback.get("notesMatch")),
    )
