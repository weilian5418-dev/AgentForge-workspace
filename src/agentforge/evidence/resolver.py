"""Resolve failure evidence from durable FK / typed metadata (D18-05)."""

from __future__ import annotations

from sqlalchemy.orm import Session

from agentforge.contracts.evidence import (
    EvidenceGap,
    EvidenceRef,
    FailureEvidenceView,
)
from agentforge.contracts.observability import CorrelationContext
from agentforge.evidence.authorization import authorize_evidence_ref
from agentforge.evidence.snapshots import build_run_evidence_snapshot
from agentforge.evidence.timeline import build_run_timeline
from agentforge.queries.authorization import AuthenticatedPrincipal


def resolve_failure(
    session: Session,
    principal: AuthenticatedPrincipal,
    *,
    operation_or_event_ref: EvidenceRef | str,
    run_id: str | None = None,
) -> FailureEvidenceView:
    if isinstance(operation_or_event_ref, str):
        if not run_id:
            raise ValueError("run_id required when ref is a bare id")
        ref = EvidenceRef(kind="operation", id=operation_or_event_ref, run_id=run_id)
    else:
        ref = operation_or_event_ref

    if ref.run_id is None and ref.kind != "run":
        raise ValueError("evidence ref requires run_id")
    effective_run = ref.id if ref.kind == "run" else ref.run_id
    assert effective_run is not None

    authorize_evidence_ref(
        session, principal, EvidenceRef(kind="run", id=effective_run, run_id=effective_run)
    )

    page = build_run_evidence_snapshot(session, principal, run_id=effective_run, depth=2, limit=100)
    timeline = build_run_timeline(session, run_id=effective_run, limit=100)

    gaps = list(page.gaps)
    # Do not fabricate missing native approvals / reviews.
    if not any(n.ref.kind == "acceptance" for n in page.nodes):
        gaps.append(
            EvidenceGap(
                code="acceptance_absent_or_unlinked",
                message="no acceptance edge in current snapshot",
                impact="legacy_partial — not full T0",
            )
        )

    recovery_hints = [
        "inspect current authorization and stop proof via existing APIs",
        "do not replay external side effects from this evidence view",
    ]

    correlation = CorrelationContext(
        run_id=effective_run,
        project_id=page.nodes[0].ref.project_id if page.nodes else None,
        operation_id=ref.id if ref.kind == "operation" else None,
        trusted=True,
    )

    return FailureEvidenceView(
        root=EvidenceRef(kind="run", id=effective_run, run_id=effective_run),
        correlation=correlation,
        timeline=timeline,
        nodes=page.nodes,
        edges=page.edges,
        gaps=gaps,
        watermarks=page.watermarks,
        recovery_hints=recovery_hints,
        full_t0_satisfied=False,
    )
