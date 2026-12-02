"""Ordered builtin session events (D17-06)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from agentforge.builtin.repository import BuiltinRepository
from agentforge.storage.models import BuiltinEventRow


def poll_session_events(
    repo: BuiltinRepository, *, session_ref: str, cursor: str | None = None
) -> list[dict[str, Any]]:
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return []
    after = 0
    if cursor:
        try:
            after = int(cursor)
        except ValueError:
            after = 0
    rows = list(
        repo.session.scalars(
            select(BuiltinEventRow)
            .where(
                BuiltinEventRow.session_id == view.session_id,
                BuiltinEventRow.sequence > after,
            )
            .order_by(BuiltinEventRow.sequence)
            .limit(100)
        ).all()
    )
    return [
        {
            "eventId": row.id,
            "sequence": row.sequence,
            "eventType": row.event_type,
            "payload": row.payload_json,
            "cursor": str(row.sequence),
            "createdAt": row.created_at.isoformat() if row.created_at else None,
        }
        for row in rows
    ]
