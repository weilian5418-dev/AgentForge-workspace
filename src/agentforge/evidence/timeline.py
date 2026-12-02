"""Bounded failure / run timelines from durable facts (D18-05)."""

from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.contracts.evidence import EvidenceRef, EvidenceTimelineEntry
from agentforge.storage.models import Event


def build_run_timeline(
    session: Session,
    *,
    run_id: str,
    limit: int = 100,
) -> list[EvidenceTimelineEntry]:
    limit = min(max(limit, 1), 500)
    rows = list(
        session.scalars(
            select(Event).where(Event.run_id == run_id).order_by(Event.sequence.asc()).limit(limit)
        ).all()
    )
    entries: list[EvidenceTimelineEntry] = []
    for row in rows:
        summary = f"{row.type}#{row.sequence}"
        entries.append(
            EvidenceTimelineEntry(
                occurred_at=row.created_at.isoformat().replace("+00:00", "Z")
                if row.created_at
                else None,
                sequence=int(row.sequence),
                kind="event",
                ref=EvidenceRef(kind="event", id=row.event_id, run_id=run_id),
                summary=summary[:512],
                authority="business_fact",
            )
        )
    return entries
