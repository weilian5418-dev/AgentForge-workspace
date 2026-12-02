"""Builtin execution inspection — never invent quiescent proof (D17-06/13)."""

from __future__ import annotations

from typing import Any

from sqlalchemy import select

from agentforge.builtin.repository import BuiltinRepository
from agentforge.storage.models import BuiltinSessionLeaseRow, BuiltinStepRow


def inspect_builtin_execution(repo: BuiltinRepository, *, session_ref: str) -> dict[str, Any]:
    view = repo.get_current_session(session_ref=session_ref)
    if view is None:
        return {"status": "failed", "detail": "unknown sessionRef"}
    lease = repo.session.get(BuiltinSessionLeaseRow, view.session_id)
    steps = list(
        repo.session.scalars(
            select(BuiltinStepRow).where(BuiltinStepRow.session_id == view.session_id)
        ).all()
    )
    open_steps = [s for s in steps if s.status in {"prepared", "dispatched", "waiting", "unknown"}]
    return {
        "status": "unknown" if open_steps or view.status in {"active", "waiting"} else "supported",
        "sessionRef": session_ref,
        "sessionStatus": view.status,
        "worker": {
            "status": "unknown" if lease is None or lease.owner is None else "leased",
            "epoch": lease.epoch if lease else view.worker_epoch,
            "owner": lease.owner if lease else None,
            "reason": "lease_inspected",
        },
        "modelCalls": {
            "status": "unknown",
            "openSteps": sum(1 for s in open_steps if s.kind == "model"),
        },
        "toolOperations": {
            "status": "unknown",
            "openSteps": sum(1 for s in open_steps if s.kind == "tool"),
        },
        "descendants": {
            "status": "supported",
            "registeredCount": 0,
            "detail": "delegation disabled; no child registry rows",
        },
        "writesQuiesced": None,
        "detail": "inspection_from_ledger_only",
    }
