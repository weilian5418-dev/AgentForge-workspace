"""Builtin stop request and quiescence evidence (D17-13)."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.orm import Session

from agentforge.builtin.inspection import inspect_builtin_execution
from agentforge.builtin.repository import BuiltinRepository
from agentforge.storage.models import (
    BuiltinSessionLeaseRow,
    BuiltinSessionRow,
    BuiltinStepRow,
    BuiltinStopReportRow,
)


def request_builtin_stop(session: Session, *, session_id: str, operation_id: str) -> dict[str, Any]:
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        return {"status": "failed", "detail": "unknown session"}
    row.control_request = f"stop:{operation_id}"
    if row.status not in {"closed", "stopped"}:
        row.status = "quiescing"
    # Bump fence so old workers cannot write results.
    lease = session.get(BuiltinSessionLeaseRow, session_id)
    if lease is not None:
        lease.epoch = (lease.epoch or 0) + 1
        lease.owner = None
        lease.cas_version = (lease.cas_version or 1) + 1
        lease.updated_at = datetime.now(UTC)
        row.worker_epoch = lease.epoch
    BuiltinRepository(session).append_session_event(
        session_id=session_id,
        event_type="stop.requested",
        payload={"operationId": operation_id},
    )
    session.flush()
    return {
        "status": "accepted",
        "stopped": False,
        "operationId": operation_id,
        "sessionId": session_id,
        "detail": "stop_request_persisted",
    }


def collect_stop_evidence(session: Session, *, session_id: str) -> dict[str, Any]:
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        return {"writesQuiesced": False, "detail": "session missing"}
    repo = BuiltinRepository(session)
    inspect = inspect_builtin_execution(repo, session_ref=row.session_ref)
    steps = list(
        session.scalars(select(BuiltinStepRow).where(BuiltinStepRow.session_id == session_id)).all()
    )
    open_steps = [s for s in steps if s.status in {"prepared", "dispatched", "waiting", "unknown"}]
    lease = session.get(BuiltinSessionLeaseRow, session_id)
    unknown_reasons: list[str] = []
    if open_steps:
        unknown_reasons.append(f"open_steps:{len(open_steps)}")
    if lease is not None and lease.owner is not None:
        unknown_reasons.append("worker_lease_held")
    if any(s.status == "unknown" for s in steps):
        unknown_reasons.append("unknown_step_status")
    from agentforge.builtin.delegates import stop_descendants

    # Delegation disabled → empty child registry is evidenced, not a hard-coded running=false lie.
    descendants = stop_descendants(session_id=session_id)
    descendants["running"] = bool(descendants.get("unknownCount"))
    writes_quiesced = len(unknown_reasons) == 0 and row.status in {
        "quiescing",
        "stopped",
        "closed",
    }
    evidence = {
        "sessionId": session_id,
        "instanceId": row.instance_id,
        "instanceAttemptId": row.instance_attempt_id,
        "workspaceId": row.workspace_id,
        "executionGeneration": row.execution_generation,
        "workerEpoch": row.worker_epoch,
        "checkedAt": datetime.now(UTC).isoformat().replace("+00:00", "Z"),
        "stopRequest": row.control_request,
        "openSteps": [{"stepId": s.id, "kind": s.kind, "status": s.status} for s in open_steps],
        "descendants": descendants,
        "inspection": inspect,
        "writesQuiesced": writes_quiesced if not unknown_reasons else False,
        "unknownReasons": unknown_reasons,
    }
    digest = hashlib.sha256(
        json.dumps(evidence, sort_keys=True, separators=(",", ":"), default=str).encode()
    ).hexdigest()
    evidence["evidenceHash"] = digest
    evidence["detail"] = "ok" if writes_quiesced else "not_quiescent"
    return evidence


def confirm_quiescence(
    session: Session, *, session_id: str, persist_report: bool = True
) -> dict[str, Any]:
    evidence = collect_stop_evidence(session, session_id=session_id)
    row = session.get(BuiltinSessionRow, session_id)
    if row is None:
        return {"status": "failed", **evidence}
    if evidence.get("writesQuiesced") is not True:
        return {"status": "blocked", **evidence}
    row.status = "stopped"
    report_id = None
    if persist_report:
        report_id = f"bstop_{uuid.uuid4().hex[:16]}"
        session.add(
            BuiltinStopReportRow(
                id=report_id,
                session_id=session_id,
                instance_id=row.instance_id,
                instance_attempt_id=row.instance_attempt_id,
                workspace_id=row.workspace_id,
                execution_generation=row.execution_generation,
                worker_epoch=row.worker_epoch,
                checked_at=datetime.now(UTC),
                stop_request_ref=row.control_request,
                evidence_json=evidence,
                evidence_hash=str(evidence["evidenceHash"]),
                writes_quiesced=True,
                unknown_reasons_json=[],
            )
        )
        BuiltinRepository(session).append_session_event(
            session_id=session_id,
            event_type="stop.confirmed",
            payload={"reportId": report_id, "evidenceHash": evidence["evidenceHash"]},
        )
    session.flush()
    return {
        "status": "succeeded",
        "reportId": report_id,
        "stopped": True,
        **evidence,
    }
