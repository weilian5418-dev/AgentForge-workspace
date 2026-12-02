"""Export accepted delivery members into the authorized project root."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session

from agentforge.artifacts.store import ArtifactStore, ArtifactStoreError
from agentforge.contracts.delivery import (
    DeliveryExportFileResult,
    DeliveryExportRequest,
    DeliveryExportResult,
)
from agentforge.core.config import Settings
from agentforge.delivery.acceptance import AcceptanceError, load_manifest_payload
from agentforge.delivery.repository import get_or_create_delivery
from agentforge.filesystem.access import ProjectFilesystemError
from agentforge.integration.objects import load_tree
from agentforge.projects.service import open_project_filesystem
from agentforge.queries.authorization import (
    AuthenticatedPrincipal,
    QueryAuthError,
    authorize_run_read,
)
from agentforge.storage.models import (
    AcceptanceDecisionRow,
    DirectoryGrantRow,
    IntegrationVersionRow,
    Project,
    Run,
)
from agentforge.storage.uow import unit_of_work_connection


class ExportError(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _latest_acceptance(session: Session, run_id: str) -> AcceptanceDecisionRow | None:
    return session.scalar(
        select(AcceptanceDecisionRow)
        .where(AcceptanceDecisionRow.run_id == run_id)
        .order_by(AcceptanceDecisionRow.created_at.desc())
        .limit(1)
    )


def _member_allowed(
    *,
    member_id: str,
    acceptance_status: str,
    accepted_ids: set[str],
    rejected_ids: set[str],
) -> bool:
    if acceptance_status == "accepted":
        return True
    if acceptance_status == "partially_accepted":
        if accepted_ids:
            return member_id in accepted_ids
        return member_id not in rejected_ids
    return False


def _append(
    files: list[DeliveryExportFileResult],
    *,
    relative_path: str,
    status: str,
    detail: str | None = None,
) -> None:
    files.append(
        DeliveryExportFileResult.model_validate(
            {
                "relativePath": relative_path[:512],
                "status": status,
                "detail": detail,
            }
        )
    )


def _write_bytes(
    fs: Any,
    relative_path: str,
    data: bytes,
    *,
    overwrite: bool,
    files: list[DeliveryExportFileResult],
) -> None:
    try:
        status = fs.write_regular_file(relative_path, data, overwrite=overwrite)
        _append(files, relative_path=relative_path, status=status)
    except ProjectFilesystemError as exc:
        _append(
            files,
            relative_path=relative_path,
            status="failed",
            detail=f"{exc.code}: {exc.message}",
        )


def export_delivery_to_project_root(
    engine: Engine,
    store: ArtifactStore,
    settings: Settings,
    *,
    principal: AuthenticatedPrincipal,
    run_id: str,
    body: DeliveryExportRequest,
) -> DeliveryExportResult:
    """Write accepted manifest content into project.root_path under the active grant."""
    if not principal.credential_id or not principal.actor_ref:
        raise ExportError("unauthorized", "principal required")

    files: list[DeliveryExportFileResult] = []

    with unit_of_work_connection(engine) as uow:
        session = uow.session
        try:
            authorize_run_read(session, principal, run_id)
        except QueryAuthError as exc:
            raise ExportError(exc.code, exc.message) from exc

        run = session.get(Run, run_id)
        assert run is not None
        delivery = get_or_create_delivery(session, run_id)
        if int(delivery.delivery_revision) != int(body.delivery_revision):
            raise ExportError(
                "delivery_revision_conflict",
                f"expected {body.delivery_revision}, current {delivery.delivery_revision}",
            )
        if delivery.invalidated_reason:
            raise ExportError("manifest_stale", "delivery pointer is invalidated")
        if delivery.acceptance_status not in {"accepted", "partially_accepted"}:
            raise ExportError(
                "acceptance_required",
                "export requires accepted or partially_accepted delivery",
            )

        try:
            row, payload = load_manifest_payload(session, store, manifest_hash=body.manifest_hash)
        except AcceptanceError as exc:
            raise ExportError(exc.code, exc.message) from exc
        if row.id != delivery.current_manifest_id:
            raise ExportError("manifest_stale", "manifest is not current delivery pointer")
        if row.manifest_hash != body.manifest_hash:
            raise ExportError("manifest_stale", "manifest hash mismatch")

        project = session.get(Project, run.project_id)
        if project is None:
            raise ExportError("project_not_found", run.project_id)
        grant = session.get(DirectoryGrantRow, project.directory_grant_id)
        if grant is None or grant.status != "active":
            raise ExportError("forbidden", "directory grant inactive")

        decision = _latest_acceptance(session, run_id)
        accepted_ids = set(decision.accepted_member_ids or []) if decision else set()
        rejected_ids = set(decision.rejected_member_ids or []) if decision else set()
        acceptance_status = delivery.acceptance_status
        project_root = project.root_path
        delivery_revision = int(delivery.delivery_revision)
        version = (
            session.get(IntegrationVersionRow, delivery.current_version_id)
            if delivery.current_version_id
            else None
        )
        version_content_hash = version.content_hash if version else None
        version_tree_hash = version.tree_manifest_hash if version else None
        members = list(payload.members)

        try:
            fs = open_project_filesystem(grant, settings)
        except Exception as exc:  # ProjectError / ProjectFilesystemError
            code = getattr(exc, "code", "filesystem_error")
            message = getattr(exc, "message", str(exc))
            raise ExportError(str(code), str(message)) from exc

    # Filesystem writes happen after DB reads are collected (same process, grant re-checked above).
    tree_members = [
        m for m in members if m.kind == "code_tree" or m.safe_relative_path in {".", "./"}
    ]
    for member in tree_members:
        if not _member_allowed(
            member_id=member.member_id,
            acceptance_status=acceptance_status,
            accepted_ids=accepted_ids,
            rejected_ids=rejected_ids,
        ):
            _append(
                files,
                relative_path=member.safe_relative_path,
                status="skipped",
                detail="member not in accepted set",
            )
            continue
        if not version_content_hash or not version_tree_hash:
            _append(
                files,
                relative_path=member.safe_relative_path,
                status="failed",
                detail="integration version tree missing",
            )
            continue
        try:
            tree = load_tree(store, version_content_hash, version_tree_hash)
        except (ArtifactStoreError, ValueError, KeyError) as exc:
            _append(
                files,
                relative_path=member.safe_relative_path,
                status="failed",
                detail=f"tree_load_failed: {exc}",
            )
            continue
        for path, entry in sorted(tree.items()):
            try:
                data = store.get_bytes(entry.content_hash)
            except ArtifactStoreError as exc:
                _append(
                    files,
                    relative_path=path,
                    status="failed",
                    detail=f"{exc.code}: {exc.message}",
                )
                continue
            _write_bytes(fs, path, data, overwrite=body.overwrite, files=files)

    for member in members:
        if member.kind == "code_tree" or member.safe_relative_path in {".", "./"}:
            continue
        if not _member_allowed(
            member_id=member.member_id,
            acceptance_status=acceptance_status,
            accepted_ids=accepted_ids,
            rejected_ids=rejected_ids,
        ):
            _append(
                files,
                relative_path=member.safe_relative_path,
                status="skipped",
                detail="member not in accepted set",
            )
            continue
        try:
            data = store.get_bytes(member.object_hash)
        except ArtifactStoreError as exc:
            _append(
                files,
                relative_path=member.safe_relative_path,
                status="failed",
                detail=f"{exc.code}: {exc.message}",
            )
            continue
        _write_bytes(
            fs,
            member.safe_relative_path,
            data,
            overwrite=body.overwrite,
            files=files,
        )

    written = sum(1 for f in files if f.status == "written")
    skipped = sum(1 for f in files if f.status in {"skipped_same", "skipped"})
    conflicts = sum(1 for f in files if f.status == "conflict")
    failed = sum(1 for f in files if f.status == "failed")

    return DeliveryExportResult.model_validate(
        {
            "runId": run_id,
            "projectRoot": project_root,
            "manifestHash": body.manifest_hash,
            "deliveryRevision": delivery_revision,
            "writtenCount": written,
            "skippedCount": skipped,
            "conflictCount": conflicts,
            "failedCount": failed,
            "files": [f.model_dump(mode="json", by_alias=True) for f in files[:5000]],
        }
    )
