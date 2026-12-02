"""Capture fixed SourceSnapshot records from adapters (D14-04)."""

from __future__ import annotations

from typing import Any
from uuid import uuid4

from sqlalchemy import select

from agentforge.contracts.retrieval import (
    CaptureSourceRequest,
    RetrievalActor,
    SourceSnapshot,
)
from agentforge.retrieval.sources import (
    SourceAdapterError,
    SourceRegistry,
    default_source_registry,
)
from agentforge.storage.models import RetrievalSourceRow


def create_source_record(
    session: Any,
    *,
    actor: RetrievalActor,
    request: CaptureSourceRequest,
    registry: SourceRegistry | None = None,
    store: Any | None = None,
) -> tuple[RetrievalSourceRow, SourceSnapshot]:
    if request.project_id != actor.project_id:
        raise SourceAdapterError("project_mismatch", "capture projectId must match actor")

    kind = request.source_kind
    source_ref = (
        request.baseline_id
        or request.candidate_id
        or request.integration_version_id
        or request.document_bundle_id
        or request.upload_id
    )
    if source_ref is None:
        if kind == "workspace_point":
            raise SourceAdapterError(
                "source_not_snapshotable",
                "workspace_point capture refused without owned frozen snapshot",
            )
        raise SourceAdapterError("source_ref_required", f"missing identity for kind={kind}")

    reg = registry or default_source_registry()
    descriptor = reg.resolve(session, actor, kind=kind, source_ref=source_ref, store=store)

    existing = session.scalars(
        select(RetrievalSourceRow).where(
            RetrievalSourceRow.project_id == actor.project_id,
            RetrievalSourceRow.binding_hash == descriptor.binding_hash,
        )
    ).one_or_none()
    if existing is not None:
        snapshot = reg.to_snapshot(descriptor, source_snapshot_id=existing.id)
        return existing, snapshot

    source_id = f"rss_{uuid4().hex}"
    row = RetrievalSourceRow(
        id=source_id,
        project_id=actor.project_id,
        kind=kind,
        source_ref=source_ref,
        source_version=None,
        baseline_id=descriptor.baseline_id,
        candidate_id=descriptor.candidate_id,
        integration_version_id=descriptor.integration_version_id,
        document_bundle_id=descriptor.document_bundle_id,
        upload_id=descriptor.upload_id,
        workspace_id=descriptor.workspace_id,
        attempt_id=descriptor.attempt_id,
        execution_generation=descriptor.execution_generation,
        environment_id=descriptor.environment_id,
        manifest_object_ref=descriptor.manifest_object_ref,
        manifest_hash=descriptor.manifest_hash,
        binding_hash=descriptor.binding_hash,
        classification="project_internal",
        evidence_status=descriptor.evidence_status,
        snapshot_policy_version="source-policy-v1",
        status="ready",
    )
    session.add(row)
    snapshot = reg.to_snapshot(descriptor, source_snapshot_id=source_id)
    return row, snapshot
