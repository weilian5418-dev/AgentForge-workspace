"""Controlled loopback preview for static web delivery candidates."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Annotated, Any, cast

from fastapi import APIRouter, Depends, Request
from fastapi.responses import FileResponse
from starlette.exceptions import HTTPException

from agentforge.artifacts.service import ArtifactBusError, ArtifactService
from agentforge.artifacts.store import ArtifactStore
from agentforge.contracts.base import ContractModel
from agentforge.contracts.common import OpaqueId, ShortText, UtcDateTime
from agentforge.core.config import Settings
from agentforge.storage.uow import unit_of_work_connection

router = APIRouter(prefix="/api/v1", tags=["preview"])


def _settings(request: Request) -> Settings:
    return cast(Settings, request.app.state.settings)


def _engine(request: Request, settings: Settings) -> Any:
    if settings.database_url is None or request.app.state.database is None:
        raise HTTPException(503, "Database is not configured")
    return request.app.state.database


def _store(settings: Settings) -> ArtifactStore:
    # Must match Artifact API / stage worker / delivery formal store root.
    return ArtifactStore(settings.state_dir / "artifact_store")


class ArtifactPreviewResponse(ContractModel):
    preview_id: OpaqueId
    candidate_id: OpaqueId
    url: ShortText
    expires_at: UtcDateTime
    note: ShortText


@router.post(
    "/artifacts/candidates/{candidate_id}/previews",
    response_model=ArtifactPreviewResponse,
    status_code=201,
)
def create_artifact_preview(
    request: Request,
    candidate_id: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> ArtifactPreviewResponse:
    client = request.client.host if request.client else ""
    if client not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(403, "preview_loopback_only: Artifact previews require loopback")
    engine = _engine(request, settings)
    try:
        with unit_of_work_connection(engine) as uow:
            data = ArtifactService(uow.session, _store(settings)).read_content_for_view(
                candidate_id
            )
            meta = ArtifactService(uow.session, _store(settings)).get_candidate(candidate_id)
    except ArtifactBusError as exc:
        raise HTTPException(404, f"{exc.code}: {exc.message}") from exc
    preview_id = f"prev_{uuid.uuid4().hex[:16]}"
    expires_at = datetime.now(UTC) + timedelta(minutes=30)
    root = settings.state_dir.resolve() / "artifact-previews" / preview_id
    root.mkdir(parents=True, exist_ok=True)
    name = Path(str(getattr(meta, "relative_path", None) or "preview.bin")).name
    target = root / name
    target.write_bytes(data)
    (root / "preview.json").write_text(
        json.dumps(
            {
                "previewId": preview_id,
                "candidateId": candidate_id,
                "entry": name,
                "expiresAt": expires_at.isoformat(),
            },
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    return ArtifactPreviewResponse(
        preview_id=preview_id,
        candidate_id=candidate_id,
        url=f"/api/v1/artifact-previews/{preview_id}/{name}",
        expires_at=expires_at,
        note="Loopback static preview staged under state dir",
    )


@router.get("/artifact-previews/{preview_id}/{entry_name}")
def serve_artifact_preview(
    request: Request,
    preview_id: str,
    entry_name: str,
    settings: Annotated[Settings, Depends(_settings)],
) -> FileResponse:
    client = request.client.host if request.client else ""
    if client not in {"127.0.0.1", "::1", "localhost"}:
        raise HTTPException(403, "preview_loopback_only: Artifact previews require loopback")
    safe_preview = "".join(ch for ch in preview_id if ch.isalnum() or ch in {"_", "-"})
    safe_entry = Path(entry_name).name
    root = settings.state_dir.resolve() / "artifact-previews" / safe_preview
    meta_path = root / "preview.json"
    if not meta_path.is_file():
        raise HTTPException(404, "preview_not_found: Preview not found")
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        expires = datetime.fromisoformat(str(meta.get("expiresAt")))
        if expires < datetime.now(UTC):
            raise HTTPException(410, "preview_expired: Preview expired")
    except (OSError, json.JSONDecodeError, ValueError, TypeError) as exc:
        raise HTTPException(404, "preview_not_found: Preview metadata invalid") from exc
    target = root / safe_entry
    if not target.is_file():
        raise HTTPException(404, "preview_entry_missing: Preview file missing")
    return FileResponse(target)
