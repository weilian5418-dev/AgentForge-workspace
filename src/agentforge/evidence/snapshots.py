"""Consistent run evidence snapshots with watermarks (D18-05)."""

from __future__ import annotations

from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.evidence import (
    DEFAULT_PAGE_LIMIT,
    MAX_EXPAND_DEPTH,
    EvidenceEdge,
    EvidenceGap,
    EvidenceNode,
    EvidencePage,
    EvidenceRef,
    SnapshotWatermark,
)
from agentforge.evidence.authorization import EvidenceAuthError, authorize_evidence_ref
from agentforge.evidence.registry import DEFAULT_REGISTRY
from agentforge.queries.authorization import AuthenticatedPrincipal
from agentforge.storage.models import (
    AcceptanceDecisionRow,
    CandidateSetRow,
    DeliveryManifestRow,
    Event,
    ReleaseRecordRow,
    Run,
    StageRow,
)


def build_run_evidence_snapshot(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    run_id: str,
    depth: int = 1,
    limit: int = DEFAULT_PAGE_LIMIT,
) -> EvidencePage:
    depth = min(max(depth, 0), MAX_EXPAND_DEPTH)
    limit = min(max(limit, 1), 500)
    root_ref = EvidenceRef(kind="run", id=run_id, run_id=run_id)
    authorize_evidence_ref(session, principal, root_ref)

    run = session.get(Run, run_id)
    if run is None:
        raise EvidenceAuthError("not_found", run_id)

    root_ref = EvidenceRef(
        kind="run",
        id=run.id,
        project_id=run.project_id,
        run_id=run.id,
        version=run.status_version,
    )

    nodes: list[EvidenceNode] = []
    edges: list[EvidenceEdge] = []
    gaps: list[EvidenceGap] = []

    run_loader = DEFAULT_REGISTRY.get("run")
    if run_loader:
        node = run_loader.load(session, principal, root_ref)
        if node:
            nodes.append(node)

    last_seq = int(run.last_sequence or 0)
    watermarks = [
        SnapshotWatermark(
            source="events",
            last_sequence=last_seq,
            status_version=run.status_version,
            as_of=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
            schema_version="1",
        ),
        SnapshotWatermark(
            source="run",
            status_version=run.status_version,
            as_of=datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        ),
    ]

    if depth >= 1:
        event_rows = list(
            session.scalars(
                select(Event)
                .where(Event.run_id == run_id)
                .order_by(Event.sequence.desc())
                .limit(min(limit, 50))
            ).all()
        )
        for ev in reversed(event_rows):
            eref = EvidenceRef(kind="event", id=ev.event_id, run_id=run_id)
            nodes.append(
                EvidenceNode(
                    ref=eref,
                    status=ev.type,
                    summary={"sequence": ev.sequence},
                )
            )
            edges.append(EvidenceEdge(from_ref=root_ref, to_ref=eref, relation="has_event"))

        stages = list(session.scalars(select(StageRow).where(StageRow.run_id == run_id)).all())
        stage_ids = [s.id for s in stages]
        for stage in stages:
            sref = EvidenceRef(kind="operation", id=stage.id, run_id=run_id)
            nodes.append(
                EvidenceNode(
                    ref=sref,
                    status=stage.status,
                    summary={"entity": "stage", "stageId": stage.id},
                )
            )
            edges.append(EvidenceEdge(from_ref=root_ref, to_ref=sref, relation="has_stage"))
            if depth >= 2:
                csets = list(
                    session.scalars(
                        select(CandidateSetRow).where(CandidateSetRow.stage_id == stage.id)
                    ).all()
                )
                if not csets:
                    gaps.append(
                        EvidenceGap(
                            code="missing_candidate_set",
                            message="no candidate set for stage",
                            ref=EvidenceRef(kind="candidate_set", id=stage.id, run_id=run_id),
                            impact="cannot claim fixed candidate evidence",
                        )
                    )
                for cs in csets:
                    cref = EvidenceRef(kind="candidate_set", id=cs.id, run_id=run_id)
                    nodes.append(
                        EvidenceNode(
                            ref=cref,
                            summary={
                                "manifestHash": cs.manifest_hash,
                                "memberCount": len(cs.members or []),
                            },
                        )
                    )
                    edges.append(
                        EvidenceEdge(
                            from_ref=sref,
                            to_ref=cref,
                            relation="has_candidate_set",
                        )
                    )

        if stage_ids:
            releases = list(
                session.scalars(
                    select(ReleaseRecordRow).where(ReleaseRecordRow.stage_id.in_(stage_ids))
                ).all()
            )
            for rel in releases[:20]:
                rref = EvidenceRef(kind="release", id=rel.id, run_id=run_id)
                nodes.append(EvidenceNode(ref=rref, summary={"entity": "release"}))
                edges.append(EvidenceEdge(from_ref=root_ref, to_ref=rref, relation="has_release"))

        manifests = list(
            session.scalars(
                select(DeliveryManifestRow).where(DeliveryManifestRow.run_id == run_id)
            ).all()
        )
        for man in manifests[:20]:
            mref = EvidenceRef(
                kind="manifest",
                id=man.id,
                run_id=run_id,
                content_hash=man.manifest_hash if len(man.manifest_hash) == 64 else None,
            )
            nodes.append(EvidenceNode(ref=mref, summary={"entity": "manifest"}))
            edges.append(EvidenceEdge(from_ref=root_ref, to_ref=mref, relation="has_manifest"))

        acceptances = list(
            session.scalars(
                select(AcceptanceDecisionRow).where(AcceptanceDecisionRow.run_id == run_id)
            ).all()
        )
        if run.status == "completed" and not acceptances:
            gaps.append(
                EvidenceGap(
                    code="missing_acceptance",
                    message="Run.completed without acceptance decision row",
                    ref=root_ref,
                    impact="cannot expand completed into full T0",
                )
            )
        for acc in acceptances[:20]:
            aref = EvidenceRef(kind="acceptance", id=acc.id, run_id=run_id)
            nodes.append(EvidenceNode(ref=aref, summary={"entity": "acceptance"}))
            edges.append(EvidenceEdge(from_ref=root_ref, to_ref=aref, relation="has_acceptance"))

    if run.status == "completed":
        gaps.append(
            EvidenceGap(
                code="full_t0_not_inferred",
                message="Run.completed is not proof of full T0 (messages/reviews/native auth)",
                ref=root_ref,
                impact="fullT0Satisfied remains false",
            )
        )

    truncated = len(nodes) >= limit
    return EvidencePage(
        nodes=nodes[:limit],
        edges=edges[:limit],
        gaps=gaps,
        watermarks=watermarks,
        depth=depth,
        truncated=truncated,
        coverage="implemented" if not gaps else "integrated",
    )


def expand_evidence_page(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    run_id: str,
    depth: int = 2,
    limit: int = DEFAULT_PAGE_LIMIT,
) -> EvidencePage:
    return build_run_evidence_snapshot(session, principal, run_id=run_id, depth=depth, limit=limit)
