"""Evidence entity resolver registry (D18-05)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from sqlalchemy.orm import Session

from agentforge.contracts.evidence import EvidenceEntityKind, EvidenceNode, EvidenceRef
from agentforge.queries.authorization import AuthenticatedPrincipal


@dataclass(frozen=True, slots=True)
class ResolverSpec:
    kind: EvidenceEntityKind
    load: Callable[..., EvidenceNode | None]


class EvidenceResolverRegistry:
    def __init__(self) -> None:
        self._resolvers: dict[EvidenceEntityKind, ResolverSpec] = {}

    def register_resolver(self, spec: ResolverSpec) -> None:
        self._resolvers[spec.kind] = spec

    def get(self, kind: EvidenceEntityKind) -> ResolverSpec | None:
        return self._resolvers.get(kind)

    def known_kinds(self) -> frozenset[EvidenceEntityKind]:
        return frozenset(self._resolvers)


def _node(
    ref: EvidenceRef,
    *,
    status: str | None = None,
    status_version: int | None = None,
    summary: dict[str, Any] | None = None,
    gaps: list[str] | None = None,
) -> EvidenceNode:
    return EvidenceNode(
        ref=ref,
        status=status,
        status_version=status_version,
        summary=summary or {},
        gaps=gaps or [],
    )


def _load_run(
    session: Session,
    principal: AuthenticatedPrincipal,
    ref: EvidenceRef,
) -> EvidenceNode | None:
    from agentforge.evidence.authorization import authorize_evidence_ref

    authorized = authorize_evidence_ref(session, principal, ref)
    from agentforge.storage.models import Run

    run = session.get(Run, authorized.id)
    if run is None:
        return None
    return _node(
        EvidenceRef(
            kind="run",
            id=run.id,
            project_id=run.project_id,
            run_id=run.id,
            version=run.status_version,
        ),
        status=run.status,
        status_version=run.status_version,
        summary={
            "mode": run.mode,
            "lastSequence": int(run.last_sequence or 0),
            "planVersion": run.plan_version,
            "assignmentVersion": run.assignment_version,
            "activeGeneration": run.active_generation,
            "collaborationState": run.collaboration_state,
        },
    )


def _load_event(
    session: Session,
    principal: AuthenticatedPrincipal,
    ref: EvidenceRef,
) -> EvidenceNode | None:
    from agentforge.evidence.authorization import authorize_evidence_ref
    from agentforge.storage.models import Event

    event = session.get(Event, ref.id)
    if event is None:
        return None
    authorize_evidence_ref(
        session,
        principal,
        EvidenceRef(kind="run", id=event.run_id, run_id=event.run_id),
    )
    return _node(
        EvidenceRef(kind="event", id=event.event_id, run_id=event.run_id),
        status=event.type,
        summary={"sequence": event.sequence, "type": event.type},
    )


def _load_candidate_set(
    session: Session,
    principal: AuthenticatedPrincipal,
    ref: EvidenceRef,
) -> EvidenceNode | None:
    from agentforge.evidence.authorization import authorize_evidence_ref
    from agentforge.storage.models import CandidateSetRow

    row = session.get(CandidateSetRow, ref.id)
    if row is None:
        return None
    run_id = getattr(row, "run_id", None) or ref.run_id
    if run_id:
        authorize_evidence_ref(
            session, principal, EvidenceRef(kind="run", id=run_id, run_id=run_id)
        )
    return _node(
        EvidenceRef(kind="candidate_set", id=row.id, run_id=run_id),
        status=getattr(row, "status", None),
        summary={"id": row.id},
    )


def build_default_registry() -> EvidenceResolverRegistry:
    registry = EvidenceResolverRegistry()
    registry.register_resolver(ResolverSpec(kind="run", load=_load_run))
    registry.register_resolver(ResolverSpec(kind="event", load=_load_event))
    registry.register_resolver(ResolverSpec(kind="candidate_set", load=_load_candidate_set))
    return registry


DEFAULT_REGISTRY = build_default_registry()
